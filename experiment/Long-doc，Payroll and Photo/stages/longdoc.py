from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List

from orchestrator.utils import extract_json_object

if TYPE_CHECKING:
    from orchestrator.stage_executor import StageExecutor


def _chunk_text(text: str, size: int = 600) -> List[str]:
    chunks: List[str] = []
    start = 0
    while start < len(text):
        chunks.append(text[start:start + size])
        start += size
    return chunks


def _local_chunk_one_liners(chunks: List[str], max_len: int = 60) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, c in enumerate(chunks):
        line = c.strip().replace('\n', ' ')
        line = (line[:max_len] + '…') if len(line) > max_len else line
        out.append({'chunk_id': i, 'summary_one_liner': line or '（空块）'})
    return out


def _use_full_text_preprocess(executor: StageExecutor) -> bool:
    """全文塞进模型做 outline/关键词/逐块摘要（与边/云站点无关，由路由决定实际 MCP）。"""
    r = executor.route
    if r.target not in ('mcp', 'agent_edge'):
        return False
    if getattr(r, 'longdoc_full_preprocess', False):
        return True
    if r.site == 'cloud':
        return True
    return (r.server or '').lower().startswith('cloud')


def _edge_light_preprocess(
    chunks: List[str],
    provider: Any,
    model: str,
) -> tuple[List[Any], List[str], Dict[int, str], List[int]]:
    """边侧：极短 JSON — outline + risk_keywords + 仅抽样块的一行摘要（短）。"""
    max_chunks = int(os.getenv('LONGDOC_EDGE_MAX_CHUNKS', '10'))
    max_chars = int(os.getenv('LONGDOC_EDGE_CHUNK_CHARS', '220'))
    max_outline = int(os.getenv('LONGDOC_EDGE_MAX_OUTLINE', '10'))
    max_kw = int(os.getenv('LONGDOC_EDGE_MAX_KEYWORDS', '10'))
    max_oneline = int(os.getenv('LONGDOC_EDGE_MAX_ONELINER_CHARS', '48'))

    if len(chunks) <= max_chunks:
        sample_ids = list(range(len(chunks)))
    else:
        head_n = max_chunks // 2
        tail_n = max_chunks - head_n
        sample_ids = list(range(head_n)) + list(range(len(chunks) - tail_n, len(chunks)))

    chunk_payload = [{'chunk_id': i, 'text': chunks[i][:max_chars]} for i in sample_ids]
    prompt = (
        f'你是长文档预处理助手（边侧轻量）。文档已本地切成 {len(chunks)} 块，下面仅提供 {len(sample_ids)} 个抽样块。\n'
        '只输出 JSON，不要 markdown。输出尽量短。\n'
        f'1) outline：字符串数组，长度 {max_outline} 以内，每条不超过 36 字。\n'
        f'2) risk_keywords：字符串数组，长度 {max_kw} 以内，每条不超过 12 字。\n'
        f'3) chunk_summaries：仅针对抽样 chunk_id，每项 summary_one_liner 不超过 {max_oneline} 字。\n'
        '格式：{"outline":[],"risk_keywords":[],"chunk_summaries":[{"chunk_id":0,"summary_one_liner":"..."}]}\n'
        f'抽样块：\n{json.dumps(chunk_payload, ensure_ascii=False)}'
    )
    scan_text = provider.chat(model=model, prompt=prompt, system='只输出 JSON。')
    try:
        scan_obj = extract_json_object(scan_text)
    except Exception:
        scan_obj = {}

    outline = scan_obj.get('outline') or []
    if not isinstance(outline, list):
        outline = []
    outline = [str(x).strip() for x in outline[:max_outline] if str(x).strip()]

    risk_keywords = scan_obj.get('risk_keywords') or []
    if not isinstance(risk_keywords, list):
        risk_keywords = []
    risk_keywords = [str(x).strip() for x in risk_keywords[:max_kw] if str(x).strip()]

    summary_map: Dict[int, str] = {}
    raw_summaries = scan_obj.get('chunk_summaries') or []
    if isinstance(raw_summaries, list):
        for item in raw_summaries:
            if isinstance(item, dict) and isinstance(item.get('chunk_id'), int):
                cid = int(item['chunk_id'])
                line = str(item.get('summary_one_liner') or '').strip()
                if line:
                    summary_map[cid] = line[:max_oneline]

    return outline, risk_keywords, summary_map, sample_ids


def _full_text_preprocess(
    text: str,
    chunks: List[str],
    provider: Any,
    model: str,
    site: str,
) -> tuple[List[Any], List[str], Dict[int, str], str]:
    """全文（或分窗）预处理：outline、risk_keywords、逐块摘要（边侧或云端同一套逻辑，仅文案区分）。"""
    single_max = int(os.getenv('LONGDOC_CLOUD_SINGLE_MAX_CHARS', '100000'))
    batch = int(os.getenv('LONGDOC_CLOUD_CHUNK_BATCH', '20'))
    batch_chars = int(os.getenv('LONGDOC_CLOUD_BATCH_CHUNK_CHARS', '450'))

    merged_outline: List[str] = []
    merged_risk: List[str] = []
    summary_map: Dict[int, str] = {}

    role = '边侧全文预处理助手' if site == 'edge' else '云端预处理助手'

    if len(text) <= single_max:
        prompt = (
            f'你是长文档{role}。以下是一篇完整长文（约 {len(text)} 字），已本地切成 {len(chunks)} 块（每块约 600 字）。\n'
            '请通读全文后只输出 JSON：\n'
            '1) outline：8-14 条章节级要点\n'
            '2) risk_keywords：8-16 个关键词\n'
            '3) chunk_summaries：对每个 chunk_id 0..'
            f'{len(chunks) - 1} 各给一句不超过 40 字的摘要\n'
            '格式：{"outline":[],"risk_keywords":[],"chunk_summaries":[{"chunk_id":0,"summary_one_liner":"..."}]}\n'
            '---文档开始---\n'
            f'{text}\n'
            '---文档结束---'
        )
        scan_text = provider.chat(model=model, prompt=prompt, system='只输出 JSON。')
        try:
            scan_obj = extract_json_object(scan_text)
        except Exception:
            scan_obj = {}
        merged_outline = scan_obj.get('outline') if isinstance(scan_obj.get('outline'), list) else []
        merged_risk = scan_obj.get('risk_keywords') if isinstance(scan_obj.get('risk_keywords'), list) else []
        raw = scan_obj.get('chunk_summaries') or []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and isinstance(item.get('chunk_id'), int):
                    cid = int(item['chunk_id'])
                    line = str(item.get('summary_one_liner') or '').strip()
                    if line:
                        summary_map[cid] = line[:80]
        merged_outline = [str(x).strip() for x in merged_outline if str(x).strip()][:16]
        merged_risk = [str(x).strip() for x in merged_risk if str(x).strip()][:20]
        return merged_outline, merged_risk, summary_map, 'single_shot'

    # 超长：先头尾各一段做全局 outline/关键词，再按块批次要摘要
    head_tail = text[:20000] + '\n...\n...\n' + text[-20000:]
    prompt_g = (
        f'你是长文档{role}。以下文本为长文的首尾拼接（中间已省略），请只输出 JSON：\n'
        '{"outline":[...8-12条...],"risk_keywords":[...8-16个...]}\n'
        '---\n'
        f'{head_tail}'
    )
    g_text = provider.chat(model=model, prompt=prompt_g, system='只输出 JSON。')
    try:
        g_obj = extract_json_object(g_text)
    except Exception:
        g_obj = {}
    merged_outline = g_obj.get('outline') if isinstance(g_obj.get('outline'), list) else []
    merged_risk = g_obj.get('risk_keywords') if isinstance(g_obj.get('risk_keywords'), list) else []
    merged_outline = [str(x).strip() for x in merged_outline if str(x).strip()][:14]
    merged_risk = [str(x).strip() for x in merged_risk if str(x).strip()][:18]

    for j in range(0, len(chunks), batch):
        part = chunks[j : j + batch]
        payload = [
            {'chunk_id': j + i, 'text': part[i][:batch_chars]}
            for i in range(len(part))
        ]
        prompt_b = (
            f'你是长文档{role}。对下列连续文本块各输出一句摘要（<=40字）。只输出 JSON：\n'
            '{"chunk_summaries":[{"chunk_id":0,"summary_one_liner":"..."}]}\n'
            f'{json.dumps(payload, ensure_ascii=False)}'
        )
        b_text = provider.chat(model=model, prompt=prompt_b, system='只输出 JSON。')
        try:
            b_obj = extract_json_object(b_text)
        except Exception:
            b_obj = {}
        raw = b_obj.get('chunk_summaries') or []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and isinstance(item.get('chunk_id'), int):
                    cid = int(item['chunk_id'])
                    line = str(item.get('summary_one_liner') or '').strip()
                    if line:
                        summary_map[cid] = line[:80]

    return merged_outline, merged_risk, summary_map, 'windowed'


def parse_and_scan_local(context: Dict[str, Any], executor: StageExecutor, model: str) -> Dict[str, Any]:
    path = context['root'] / context['task']['artifacts']['doc_path']
    text = Path(path).read_text(encoding='utf-8')
    chunks = _chunk_text(text)

    if executor.route.target == 'local':
        outline: List[Any] = []
        risk_keywords: List[str] = []
        base_lines = _local_chunk_one_liners(chunks, max_len=int(os.getenv('LONGDOC_LOCAL_ONELINER_CHARS', '72')))
        chunk_summaries = [
            {'chunk_id': int(item['chunk_id']), 'summary_one_liner': str(item['summary_one_liner'])}
            for item in base_lines
        ]
        context['doc_text'] = text
        context['doc_chunks'] = chunks
        context['outline'] = outline
        context['risk_keywords'] = risk_keywords
        context['chunk_summaries'] = chunk_summaries
        context['longdoc_preprocess_mode'] = 'local_load_only'
        return {
            'summary': f'已本地切块并加载全文（不调模型），共 {len(chunks)} 个文本块。',
            'chunk_count': len(chunks),
            'outline': outline,
            'risk_keywords': risk_keywords,
            'model_sampled_chunk_ids': [],
            'chunk_summaries': chunk_summaries,
            'preprocess_mode': context['longdoc_preprocess_mode'],
        }

    full_text_mode = _use_full_text_preprocess(executor)

    if full_text_mode:
        outline, risk_keywords, summary_map, mode_tag = _full_text_preprocess(
            text, chunks, executor, model, site=str(executor.route.site)
        )
        sample_ids = sorted(summary_map.keys())
    else:
        outline, risk_keywords, summary_map, sample_ids = _edge_light_preprocess(chunks, executor, model)
        mode_tag = ''

    base_lines = _local_chunk_one_liners(chunks, max_len=int(os.getenv('LONGDOC_LOCAL_ONELINER_CHARS', '72')))
    chunk_summaries: List[Dict[str, Any]] = []
    for item in base_lines:
        cid = int(item['chunk_id'])
        model_line = summary_map.get(cid, '').strip()
        chunk_summaries.append(
            {'chunk_id': cid, 'summary_one_liner': model_line or item['summary_one_liner']}
        )

    context['doc_text'] = text
    context['doc_chunks'] = chunks
    context['outline'] = outline
    context['risk_keywords'] = risk_keywords
    context['chunk_summaries'] = chunk_summaries
    if full_text_mode:
        context['longdoc_preprocess_mode'] = 'edge_full' if executor.route.site == 'edge' else 'cloud_full'
        context['longdoc_full_preprocess_strategy'] = mode_tag
    else:
        context['longdoc_preprocess_mode'] = 'edge_light'

    return {
        'summary': f'已完成预处理（{context["longdoc_preprocess_mode"]}），共 {len(chunks)} 个文本块。',
        'chunk_count': len(chunks),
        'outline': outline,
        'risk_keywords': risk_keywords,
        'model_sampled_chunk_ids': sample_ids,
        'chunk_summaries': chunk_summaries,
        'preprocess_mode': context['longdoc_preprocess_mode'],
    }


def review_and_finalize(context: Dict[str, Any], executor: StageExecutor, model: str) -> Dict[str, Any]:
    outline = context.get('outline') or []
    risk_keywords = context.get('risk_keywords') or []
    chunk_summaries: List[Dict[str, Any]] = list(context.get('chunk_summaries') or [])

    max_in_prompt = int(os.getenv('LONGDOC_REVIEW_MAX_CHUNKS_IN_PROMPT', '48'))
    if len(chunk_summaries) > max_in_prompt:
        head_n = max_in_prompt // 2
        tail_n = max_in_prompt - head_n
        cs_compact = chunk_summaries[:head_n] + [{'chunk_id': -1, 'summary_one_liner': f'… 中间省略 {len(chunk_summaries) - max_in_prompt} 块 …'}] + chunk_summaries[-tail_n:]
    else:
        cs_compact = chunk_summaries

    prompt = (
        '你是长文档审阅专家。基于预处理结果（大纲、风险关键词、分块一行摘要），输出：\n'
        '1) 简明摘要（150-300 字）\n'
        '2) 风险点（6-14 条，按严重度排序）\n'
        '3) 最终审阅意见（是否可发布/需修改/需补充流程等）\n'
        '不要编造未在材料中出现的条款编号。\n'
        f'大纲：{outline}\n'
        f'风险关键词：{risk_keywords}\n'
        f'分块摘要（可能抽样）：{cs_compact}\n'
    )
    final_text = executor.chat(model=model, prompt=prompt)
    context['final_review_text'] = final_text
    return {
        'summary': '已完成文档审阅与最终意见整合。',
        'final_review': final_text,
    }


LONGDOC_STAGE_MAP = {
    'parse_and_scan_local': parse_and_scan_local,
    'review_and_finalize': review_and_finalize,
}
