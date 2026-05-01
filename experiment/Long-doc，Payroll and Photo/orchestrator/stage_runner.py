from __future__ import annotations

import argparse
import sys
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Callable, List

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from orchestrator.planner import load_task, build_plan
from orchestrator.stage_executor import StageExecutor
from orchestrator.mcp_router import parse_override_map, resolve_stage_route
from orchestrator.utils import load_env_file, read_json, write_json
from orchestrator.metrics import (
    cloud_token_totals,
    experiment_cost_breakdown,
    merge_usage_by_site,
    usage_for_stage_calls,
)
from stages.payroll import PAYROLL_STAGE_MAP
from stages.longdoc import LONGDOC_STAGE_MAP
from stages.photo_math import PHOTO_STAGE_MAP


STAGE_MAP: Dict[str, Callable[[Dict[str, Any], Any, str], Dict[str, Any]]] = {}
STAGE_MAP.update(PAYROLL_STAGE_MAP)
STAGE_MAP.update(LONGDOC_STAGE_MAP)
STAGE_MAP.update(PHOTO_STAGE_MAP)


def _load_policy(root: Path, group: str) -> Dict[str, Any]:
    policies = read_json(root / 'config' / 'policies.json')['policies']
    return policies[group]


def _append_jsonl(path: Path, obj: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')


def run_task(root: Path, task_path: str, mock: bool = False, route_profile: str = 'default', override_items: list[str] | None = None) -> Dict[str, Any]:
    task = load_task(root, task_path)
    plan = build_plan(root, task, profile=route_profile, override_items=override_items)
    policy = _load_policy(root, task['task_group'])
    overrides = parse_override_map(override_items or []) if override_items else {}

    # 按 route_profile 分目录，便于同一任务多组对照实验而不互相覆盖 summary.json
    safe_profile = route_profile.replace('/', '_').replace('..', '_')
    task_out_dir = root / 'outputs' / task['task_id'] / safe_profile
    task_out_dir.mkdir(parents=True, exist_ok=True)
    log_path = task_out_dir / 'stage_log.jsonl'
    if log_path.exists():
        log_path.unlink()

    context: Dict[str, Any] = {
        'root': root,
        'task': task,
        'policy': policy,
        'artifacts': {},
        'route_profile': route_profile,
    }

    print(f"=== Running task: {task['task_id']} ===")
    print(f"Task text: {task['task_text']}")
    print(f"Route profile: {route_profile}")

    run_started = time.perf_counter()
    run_started_wall = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    results = []
    stage_duration_ms: Dict[str, float] = {}
    stage_model_duration_ms: Dict[str, float] = {}
    token_rows: List[Dict[str, Any]] = []

    for item in plan:
        stage_id = item['stage']
        route = resolve_stage_route(root, task['task_id'], stage_id, profile=route_profile, overrides=overrides)
        executor = StageExecutor(root=root, route=route, mock=mock)
        t0 = time.perf_counter()
        try:
            fn = STAGE_MAP[stage_id]
            result = fn(context, executor, item['model'])
        finally:
            executor.close()
        duration_ms = round((time.perf_counter() - t0) * 1000, 3)
        stage_duration_ms[stage_id] = duration_ms
        model_duration_ms = round(sum(float(c.get('duration_ms', 0.0) or 0.0) for c in executor.calls), 3)
        stage_model_duration_ms[stage_id] = model_duration_ms
        usage_row = usage_for_stage_calls(str(item['site']), executor.calls)
        token_rows.append(usage_row)

        context['artifacts'][stage_id] = result
        event = {
            'timestamp': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
            'stage': stage_id,
            'duration_ms': duration_ms,
            'model_duration_ms': model_duration_ms,
            'site': item['site'],
            'target': item['target'],
            'server': item['server'],
            'tool': item['tool'],
            'local_tool': item['local_tool'],
            'model': item['model'],
            'profile': route_profile,
            'used_llm': bool(executor.calls),
            'llm_calls': executor.calls,
            'token_usage_stage': usage_row,
            'summary': result.get('summary', ''),
        }
        _append_jsonl(log_path, event)
        results.append({
            **item,
            **result,
            'llm_calls': executor.calls,
            'duration_ms': duration_ms,
            'model_duration_ms': model_duration_ms,
            'token_usage_stage': usage_row,
        })
        if item['target'] == 'mcp':
            route_note = f"{item['server']}.{item['tool']}"
        elif item['target'] == 'agent_edge':
            route_note = 'agent_edge'
        else:
            route_note = item['local_tool'] or 'local'
        call_note = f" | llm_calls={len(executor.calls)}" if executor.calls else " | llm_calls=0"
        print(
            f"[{stage_id}] {item['site']} / {route_note} / {item['model'] or '-'} "
            f"| stage={duration_ms}ms model={model_duration_ms}ms -> {result.get('summary', '')}{call_note}"
        )

    if 'final_report' in context:
        (task_out_dir / 'final_report.txt').write_text(str(context['final_report']), encoding='utf-8')
    if 'final_review_text' in context:
        (task_out_dir / 'final_review.txt').write_text(str(context['final_review_text']), encoding='utf-8')
    if 'final_answer_text' in context:
        (task_out_dir / 'final_answer.txt').write_text(str(context['final_answer_text']), encoding='utf-8')

    total_duration_ms = round((time.perf_counter() - run_started) * 1000, 3)
    total_model_duration_ms = round(sum(stage_model_duration_ms.values()), 3)
    by_site = merge_usage_by_site(token_rows)
    cloud_tot = cloud_token_totals(by_site)
    cost_estimate = experiment_cost_breakdown(by_site)

    cost_usd: Dict[str, Any] | None = None
    cin = os.getenv('EXPERIMENT_CLOUD_INPUT_PER_1M_USD')
    cout = os.getenv('EXPERIMENT_CLOUD_OUTPUT_PER_1M_USD')
    cloud_slice = cost_estimate['by_site_usd'].get('cloud')
    if cin and cout and cloud_slice is not None:
        try:
            cost_usd = {
                'currency': 'USD',
                'cloud_estimated_total': cloud_slice,
                'pricing_input_per_1m': float(cin),
                'pricing_output_per_1m': float(cout),
            }
        except ValueError:
            cost_usd = None

    def _tok_triplet(site: str) -> tuple[int, int, int]:
        b = by_site.get(site) or {}
        p = int(b.get('prompt_tokens', 0))
        c = int(b.get('completion_tokens', 0))
        t = int(b.get('total_tokens', 0))
        if t == 0 and (p or c):
            t = p + c
        return p, c, t

    td, te, tc = (_tok_triplet('device'), _tok_triplet('edge'), _tok_triplet('cloud'))
    cost_terminal = (
        f"{cost_estimate['total_usd']:.6f}"
        if cost_estimate['total_usd'] is not None
        else 'n/a'
    )
    print(
        '=== Run totals ===\n'
        f'total_duration_ms={total_duration_ms:.3f} total_model_duration_ms={total_model_duration_ms:.3f} '
        f'estimated_cost_usd={cost_terminal}\n'
        f'tokens: device prompt={td[0]} completion={td[1]} total={td[2]} | '
        f'edge prompt={te[0]} completion={te[1]} total={te[2]} | '
        f'cloud prompt={tc[0]} completion={tc[1]} total={tc[2]}'
    )

    summary = {
        'task_id': task['task_id'],
        'task_group': task['task_group'],
        'route_profile': route_profile,
        'experiment': {
            'run_started_at': run_started_wall,
            'run_finished_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
            'stage_duration_ms': stage_duration_ms,
            # 论文主对比建议使用 *_model_duration_ms（只统计模型/工具调用耗时，不把本地脚本耗时计入）。
            'stage_model_duration_ms': stage_model_duration_ms,
            'total_duration_ms': total_duration_ms,
            'total_model_duration_ms': total_model_duration_ms,
            'token_usage_by_site': by_site,
            'cloud_token_totals': cloud_tot,
            'cloud_cost_estimate': cost_usd,
            'cost_estimate': cost_estimate,
        },
        'plan': plan,
        'results': results,
    }
    write_json(task_out_dir / 'summary.json', summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--task', required=True, help='Relative path from workspace root, e.g. tasks/payroll_avg_salary.json')
    parser.add_argument('--mock', action='store_true', help='Use mock provider even if API env vars are present')
    parser.add_argument('--route-profile', default='default', help='Route profile defined in config/mcp_route_profiles.json')
    parser.add_argument('--override', action='append', default=[], help='Override one stage route. Format: task.stage=agent_edge OR task.stage=local:<tool> OR task.stage=<server>.<tool>[:model]')
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    load_env_file(root / '.env', override=True)
    if args.mock:
        os.environ['MCP_MOCK'] = '1'
    run_task(root=root, task_path=args.task, mock=args.mock, route_profile=args.route_profile, override_items=args.override)


if __name__ == '__main__':
    main()
