from __future__ import annotations

import os
from typing import Any, Dict, List, Optional


def _add_usage_totals(target: Dict[str, int], usage: Optional[Dict[str, Any]]) -> None:
    if not usage or not isinstance(usage, dict):
        return
    pt, ct, tt = usage.get('prompt_tokens'), usage.get('completion_tokens'), usage.get('total_tokens')
    if isinstance(pt, int) and pt >= 0:
        target['prompt_tokens'] += pt
    if isinstance(ct, int) and ct >= 0:
        target['completion_tokens'] += ct
    if isinstance(tt, int) and tt >= 0:
        target['total_tokens'] += tt
    elif isinstance(pt, int) and isinstance(ct, int):
        target['total_tokens'] += pt + ct


def _accumulate_from_call_record(target: Dict[str, int], rec: Dict[str, Any]) -> None:
    _add_usage_totals(target, rec.get('usage'))
    for sub in rec.get('raw_calls') or []:
        if isinstance(sub, dict):
            _add_usage_totals(target, sub.get('usage'))
    structured = rec.get('structured')
    if isinstance(structured, dict):
        for sub in structured.get('llm_calls') or []:
            if isinstance(sub, dict):
                _add_usage_totals(target, sub.get('usage'))


def usage_for_stage_calls(site: str, calls: List[Dict[str, Any]]) -> Dict[str, Any]:
    """从单阶段 executor.calls 汇总 token（该阶段路由的 site：cloud / edge / device）。"""
    t = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
    for rec in calls:
        if isinstance(rec, dict):
            _accumulate_from_call_record(t, rec)
    out = {'site': site, **t}
    if t['total_tokens'] == 0 and (t['prompt_tokens'] or t['completion_tokens']):
        out['total_tokens'] = t['prompt_tokens'] + t['completion_tokens']
    return out


def cloud_token_totals(by_site: Dict[str, Dict[str, int]]) -> Dict[str, int]:
    c = by_site.get('cloud', {})
    return {
        'prompt_tokens': int(c.get('prompt_tokens', 0)),
        'completion_tokens': int(c.get('completion_tokens', 0)),
        'total_tokens': int(c.get('total_tokens', 0)),
    }


def merge_usage_by_site(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    bucket: Dict[str, Dict[str, int]] = {}
    for row in rows:
        site = str(row.get('site', 'unknown'))
        b = bucket.setdefault(site, {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0})
        b['prompt_tokens'] += int(row.get('prompt_tokens', 0))
        b['completion_tokens'] += int(row.get('completion_tokens', 0))
        b['total_tokens'] += int(row.get('total_tokens', 0))
    return bucket


def rough_cost_usd(
    prompt_tokens: int,
    completion_tokens: int,
    input_per_million: float,
    output_per_million: float,
) -> float:
    return (prompt_tokens / 1_000_000.0) * input_per_million + (completion_tokens / 1_000_000.0) * output_per_million


def experiment_cost_breakdown(by_site: Dict[str, Dict[str, int]]) -> Dict[str, Any]:
    """USD estimate from EXPERIMENT_{CLOUD|EDGE|DEVICE}_INPUT_PER_1M_USD and _OUTPUT_PER_1M_USD when both set."""
    by_site_usd: Dict[str, Any] = {}
    total = 0.0
    any_pricing = False
    pricing_meta: Dict[str, Dict[str, float]] = {}
    for site in ('cloud', 'edge', 'device'):
        prefix = site.upper()
        inp_s = os.getenv(f'EXPERIMENT_{prefix}_INPUT_PER_1M_USD')
        outp_s = os.getenv(f'EXPERIMENT_{prefix}_OUTPUT_PER_1M_USD')
        b = by_site.get(site) or {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
        pt = int(b.get('prompt_tokens', 0))
        ct = int(b.get('completion_tokens', 0))
        if not inp_s or not outp_s:
            by_site_usd[site] = None
            continue
        try:
            inp_f = float(inp_s)
            outp_f = float(outp_s)
            c = rough_cost_usd(pt, ct, inp_f, outp_f)
            any_pricing = True
            rounded = round(c, 6)
            by_site_usd[site] = rounded
            total += c
            pricing_meta[site] = {'input_per_1m_usd': inp_f, 'output_per_1m_usd': outp_f}
        except ValueError:
            by_site_usd[site] = None
    return {
        'currency': 'USD',
        'total_usd': round(total, 6) if any_pricing else None,
        'by_site_usd': by_site_usd,
        'pricing_per_1m_usd': pricing_meta,
    }
