#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.common import load_jsonl, percentile, save_json, walk_jsonl

OUT_MODEL = ROOT / 'telemetry' / 'aggregates' / 'latest_by_site_model.json'
OUT_SITE = ROOT / 'telemetry' / 'aggregates' / 'latest_by_site.json'


def aggregate(raw_dir: str | Path = ROOT / 'telemetry' / 'raw') -> Dict[str, Any]:
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    site_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for path in walk_jsonl(raw_dir):
        for row in load_jsonl(path):
            site = str(row.get('site', ''))
            model_id = str(row.get('canonical_id') or row.get('model_id') or '')
            if site:
                site_groups[site].append(row)
            if site and model_id:
                groups[f'{site}::{model_id}'].append(row)
    model_summary: Dict[str, Any] = {}
    for key, rows in groups.items():
        e2e = [float(r.get('e2e_ms', 0.0)) for r in rows if r.get('probe_type') == 'text_short' and r.get('e2e_ms') is not None]
        ttft = [float(r.get('ttft_ms', 0.0)) for r in rows if r.get('probe_type') == 'text_short' and r.get('ttft_ms') is not None]
        tps = [float(r.get('output_tps', 0.0)) for r in rows if r.get('probe_type') == 'text_short' and r.get('output_tps') is not None]
        discovery = [r for r in rows if r.get('probe_type') == 'models_discovery']
        latest_discovery = discovery[-1] if discovery else {}
        latest_text = [r for r in rows if r.get('probe_type') == 'text_short']
        latest_text_row = latest_text[-1] if latest_text else {}
        model_summary[key] = {
            'samples': len(rows),
            'p50_e2e_ms': round(percentile(e2e, 0.50), 2),
            'p95_e2e_ms': round(percentile(e2e, 0.95), 2),
            'p50_ttft_ms': round(percentile(ttft, 0.50), 2),
            'p95_ttft_ms': round(percentile(ttft, 0.95), 2),
            'p50_output_tps': round(percentile(tps, 0.50), 2),
            'last_source': rows[-1].get('source', ''),
            'last_seen': rows[-1].get('ts', ''),
            'last_http_probe_ms': round(float(latest_discovery.get('http_probe_ms', 0.0)), 2),
            'models_api_reachable': bool(latest_discovery.get('models_api_reachable', False)),
            'last_discovery_source': latest_discovery.get('source', ''),
            'last_ttft_source': latest_text_row.get('ttft_source', ''),
        }
    site_summary: Dict[str, Any] = {}
    for site, rows in site_groups.items():
        discovery_rows = [r for r in rows if r.get('probe_type') == 'models_discovery']
        latest_discovery = discovery_rows[-1] if discovery_rows else {}
        site_summary[site] = {
            'samples': len(rows),
            'last_seen': rows[-1].get('ts', ''),
            'models_api_reachable': bool(latest_discovery.get('models_api_reachable', False)),
            'last_http_probe_ms': round(float(latest_discovery.get('http_probe_ms', 0.0)), 2),
            'last_discovery_source': latest_discovery.get('source', ''),
        }
    save_json(OUT_MODEL, model_summary)
    save_json(OUT_SITE, site_summary)
    return {'latest_by_site_model': model_summary, 'latest_by_site': site_summary}


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--raw-dir', default=str(ROOT / 'telemetry' / 'raw'))
    args = parser.parse_args(argv)
    payload = aggregate(args.raw_dir)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
