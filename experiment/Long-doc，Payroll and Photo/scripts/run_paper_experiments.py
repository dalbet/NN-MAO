#!/usr/bin/env python3
"""
论文/主实验批量跑 stage_runner：同一任务 × 多 route_profile，输出分目录 summary + 总 manifest。

示例：
  python scripts/run_paper_experiments.py --mock \\
    --tasks tasks/longdoc_review.json tasks/photo_math.json \\
    --profiles default ours cloud_only edge_only device_only all_edge control_single_site_edge exp2_static_whole_cloud

云端美元成本（可选）：在环境中设置
  EXPERIMENT_CLOUD_INPUT_PER_1M_USD=0.5
  EXPERIMENT_CLOUD_OUTPUT_PER_1M_USD=1.5
（数值仅为占位，请换成你使用模型的价目。）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orchestrator.stage_runner import run_task
from orchestrator.utils import load_env_file


def main() -> None:
    parser = argparse.ArgumentParser(description='Batch stage_runner for paper experiments')
    parser.add_argument('--tasks', nargs='+', required=True, help='Task JSON paths relative to workspace root')
    parser.add_argument(
        '--profiles',
        nargs='+',
        default=[
            'default',
            'ours',
            'cloud_only',
            'edge_only',
            'device_only',
            'all_edge',
            'control_single_site_edge',
            'exp2_static_whole_cloud',
        ],
        help='Route profiles from config/mcp_route_profiles.json',
    )
    parser.add_argument('--mock', action='store_true', help='Force mock providers')
    parser.add_argument('--continue-on-error', action='store_true', help='Skip failed (task,profile) pairs')
    args = parser.parse_args()

    load_env_file(ROOT / '.env')
    if args.mock:
        os.environ['MCP_MOCK'] = '1'

    started = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    manifest: dict = {
        'started_at': started,
        'workspace': str(ROOT),
        'mock': bool(args.mock),
        'runs': [],
        'failures': [],
    }

    for task_path in args.tasks:
        for profile in args.profiles:
            try:
                summary = run_task(
                    root=ROOT,
                    task_path=task_path,
                    mock=args.mock,
                    route_profile=profile,
                    override_items=None,
                )
                task_id = summary['task_id']
                safe = profile.replace('/', '_').replace('..', '_')
                out_dir = ROOT / 'outputs' / task_id / safe
                rel_summary = str(out_dir / 'summary.json').replace(str(ROOT) + os.sep, '')
                manifest['runs'].append(
                    {
                        'task': task_path,
                        'task_id': task_id,
                        'route_profile': profile,
                        'summary_json': rel_summary,
                        'total_duration_ms': summary.get('experiment', {}).get('total_duration_ms'),
                        'cloud_token_totals': summary.get('experiment', {}).get('cloud_token_totals'),
                        'cloud_cost_estimate': summary.get('experiment', {}).get('cloud_cost_estimate'),
                    }
                )
                print(f'OK {task_id} / {profile} -> {rel_summary}')
            except Exception as e:
                err = {'task': task_path, 'profile': profile, 'error': str(e), 'traceback': traceback.format_exc()}
                manifest['failures'].append(err)
                print(f'FAIL {task_path} / {profile}: {e}', file=sys.stderr)
                if not args.continue_on_error:
                    raise

    manifest['finished_at'] = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    bench_dir = ROOT / 'outputs' / '_experiments'
    bench_dir.mkdir(parents=True, exist_ok=True)
    stamp = started.replace(':', '').split('.')[0]
    manifest_path = bench_dir / f'manifest_{stamp}.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    latest = bench_dir / 'manifest_latest.json'
    latest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Manifest: {manifest_path}')


if __name__ == '__main__':
    main()
