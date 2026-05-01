from __future__ import annotations

from typing import Any, Dict, List

MAX_MODEL_ITEMS = 5
MAX_MODEL_TEXT_CHARS = 90


def confidence_from_evidence(levels: List[str]) -> str:
    if not levels:
        return '低'
    live = sum(1 for x in levels if x == 'live')
    fallback = sum(1 for x in levels if x == 'fallback')
    if live >= max(1, len(levels) // 2):
        return '高'
    if fallback <= len(levels) // 2:
        return '中'
    return '低'


def _summarize_models(
    models: List[str],
    max_items: int = MAX_MODEL_ITEMS,
    max_chars: int = MAX_MODEL_TEXT_CHARS,
    prefix: str = '本轮发现模型',
) -> str:
    if not models:
        return '本轮未发现任何模型 id'
    shown: List[str] = []
    total = len(models)
    for idx, model in enumerate(models):
        candidate = ', '.join(shown + [model])
        if idx >= max_items or len(candidate) > max_chars:
            break
        shown.append(model)
    if not shown:
        shown = [models[0]]
    omitted = total - len(shown)
    base = f'{prefix}（共 {total} 个）：' + ', '.join(shown)
    if omitted > 0:
        base += f'；其余 {omitted} 个已省略'
    return base


def _fmt_ms(value: Any) -> str:
    try:
        x = float(value)
    except Exception:
        return '无'
    return '无' if x <= 0 else f'{x:.2f} ms'


def _fmt_tps(value: Any) -> str:
    try:
        x = float(value)
    except Exception:
        return '无'
    return '无' if x <= 0 else f'{x:.2f} tok/s'


def _constraint_labels(row: Dict[str, Any]) -> str:
    labels = [str(x.get('label', '')) for x in row.get('hard_constraints', []) if str(x.get('label', ''))]
    return '、'.join(labels) if labels else '无显式硬约束'


def summarize_plan(
    best: Dict[str, Any],
    alternatives: List[Dict[str, Any]],
    task_notes: List[str],
    site_observations: List[Dict[str, Any]],
    task_graph: Dict[str, Any] | None = None,
) -> str:
    lines: List[str] = []
    lines.append('【本轮规划结论】')

    assignments = best.get('assignments') or []
    if assignments:
        for row in assignments:
            stage_label = f"{row.get('stage_display_name', row.get('stage', ''))}（{row.get('stage_internal_name', row.get('kind', row.get('stage', '')))}）"
            model_profile = row.get('stage_model_profile', '未给出')
            llm_need = row.get('stage_llm_need', '中')
            status = row.get('status', 'assigned')

            if status != 'assigned':
                lines.append(
                    f"- 阶段 {stage_label}：当前未形成可执行推荐；"
                    f"该阶段建议模型画像：{model_profile}；"
                    f"大模型需求强度：{llm_need}；"
                    f"硬约束：{_constraint_labels(row)}；"
                    f"原因：{row.get('reason', '当前阶段在本轮候选中没有满足硬约束的模型。')}"
                )
                continue

            comps = row.get('components') or {}
            metrics = row.get('metrics') or {}

            lines.append(
                f"- 阶段 {stage_label}：建议放在 {row.get('site', '未知')}，模型 {row.get('model_id', '未知')}；"
                f"该阶段建议模型画像：{model_profile}；大模型需求强度：{llm_need}；"
                f"硬约束：{_constraint_labels(row)}；"
                f"适配度 {float(comps.get('fit', 0.0)):.2f}，"
                f"时延分 {float(comps.get('latency', 0.0)):.2f}，"
                f"风险分 {float(comps.get('risk', 0.0)):.2f}，"
                f"隐私分 {float(comps.get('privacy', 0.0)):.2f}，"
                f"成本分 {float(comps.get('cost', 0.0)):.2f}；"
                f"观测 TTFT {_fmt_ms(metrics.get('ttft_ms', 0.0))}，"
                f"E2E {_fmt_ms(metrics.get('latency_ms', 0.0))}，"
                f"吞吐 {_fmt_tps(metrics.get('output_tps', 0.0))}。"
            )
    else:
        lines.append('- 当前没有形成可执行的阶段级推荐。最常见原因是：本轮 discovery 没发现 live 模型，或硬约束过滤后没有任何候选剩余。')

    if task_graph and task_graph.get('stages'):
        lines.append('')
        lines.append('【任务阶段（用户可读名 + 内部名）】')
        for stage in task_graph.get('stages', []):
            stage_label = f"{stage.get('display_name', stage.get('id', ''))}（{stage.get('internal_name', stage.get('kind', stage.get('id', '')))}）"
            parents = '、'.join(stage.get('parents', [])) if stage.get('parents') else '根节点'
            lines.append(
                f"- {stage_label}：父节点 {parents}；建议模型画像：{stage.get('model_profile', '未给出')}；"
                f"大模型需求强度：{stage.get('llm_need', '中')}；"
                f"硬约束：{_constraint_labels(stage)}"
            )
        if task_graph.get('edges'):
            edge_text = '；'.join(f"{row.get('from', '')} -> {row.get('to', '')}" for row in task_graph.get('edges', []))
            lines.append('【DAG 边】' + edge_text)
        validator = task_graph.get('validator', {}) or {}
        if validator:
            lines.append(
                f"【任务图来源】{task_graph.get('source', 'unknown')}；validator 状态 {validator.get('status', 'unknown')}；"
                f"root={','.join(validator.get('root_nodes', [])) or '无'}；sink={','.join(validator.get('sink_nodes', [])) or '无'}"
            )

    lines.append('')
    lines.append('【本轮站点观测】')
    if site_observations:
        for obs in site_observations:
            base = f"- {obs.get('site', 'unknown')}：/v1/models {'可达' if obs.get('models_api_reachable') else '不可达'}"
            if obs.get('http_probe_ms', 0) > 0:
                base += f"，健康探测耗时 {float(obs['http_probe_ms']):.2f} ms"

            discovered = obs.get('discovered_live_models') or obs.get('models', [])
            base += '，' + _summarize_models(discovered, prefix='本轮发现 live 模型')

            probed = obs.get('probed_models', [])
            if probed:
                base += '；' + _summarize_models(
                    probed,
                    max_items=MAX_MODEL_ITEMS,
                    max_chars=MAX_MODEL_TEXT_CHARS,
                    prefix='本轮文本实测候选',
                )
                if obs.get('unprobed_live_model_count', 0) > 0:
                    base += f"；其余 {obs['unprobed_live_model_count']} 个 live 模型未做本轮实时测量，但仍可作为候选，主要依赖模型能力先验"

            metric_rows = [x for x in obs.get('probed_model_metrics', []) if x.get('ok')]
            if metric_rows:
                metric_rows.sort(
                    key=lambda x: (
                        float(x.get('e2e_ms', 0.0) or 0.0) <= 0,
                        float(x.get('e2e_ms', 0.0) or 0.0),
                        float(x.get('ttft_ms', 0.0) or 0.0),
                        -float(x.get('output_tps', 0.0) or 0.0),
                    )
                )
                rep = metric_rows[0]
                base += (
                    f"；本轮文本探测代表模型 {rep.get('model_id', '')}，"
                    f"TTFT {_fmt_ms(rep.get('ttft_ms', 0.0))}，"
                    f"E2E {_fmt_ms(rep.get('e2e_ms', 0.0))}，"
                    f"吞吐 {_fmt_tps(rep.get('output_tps', 0.0))}"
                )
            elif obs.get('best_probe_model'):
                base += (
                    f"；本轮文本探测代表模型 {obs.get('best_probe_model', '')}，"
                    f"TTFT {_fmt_ms(obs.get('best_ttft_ms', 0.0))}，"
                    f"E2E {_fmt_ms(obs.get('best_e2e_ms', 0.0))}，"
                    f"吞吐 {_fmt_tps(obs.get('best_output_tps', 0.0))}"
                )

            failed_rows = [x for x in obs.get('probed_model_metrics', []) if not x.get('ok') and x.get('error')]
            if failed_rows:
                shown = '; '.join(f"{r.get('model_id', '')}: {r.get('error', '')}" for r in failed_rows[:2])
                base += f"；本轮部分实测失败：{shown}"

            if obs.get('error'):
                base += f"，错误：{obs['error']}"

            lines.append(base)
    else:
        lines.append('- 本轮没有任何站点观测结果。')

    lines.append('')
    lines.append(f"【总体置信度】{best.get('confidence', '低')}；阶段切换次数 {best.get('transitions', 0)}。")
    if task_notes:
        lines.append('【任务图说明】' + '；'.join(task_notes))

    lines.append('')
    lines.append('【探测与规划原则】')
    lines.append('- 第一步只做站点级轻量发现：获取 live 模型 id、接口是否可达、健康探测耗时。')
    lines.append('- 第二步按任务阶段做候选筛选：先应用硬约束，再对少量候选做文本健康探测。')
    lines.append('- 当前版本不做视觉/音频 probe，因此视觉或语音阶段的结论主要依赖硬约束过滤 + 文本健康探测 + 模型能力先验。')
    lines.append('- 推理阶段不要求候选必须是纯文本模型；只要满足该阶段硬约束并综合得分更高，视觉/语音模型也可以用于推理阶段。')
    return '\n'.join(lines)