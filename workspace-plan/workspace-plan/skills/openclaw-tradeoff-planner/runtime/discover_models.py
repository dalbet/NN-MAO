#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.common import (
    append_jsonl,
    build_headers,
    load_json,
    normalize_base,
    normalize_model_id,
    save_json,
    timed_request,
    utc_now_iso,
)

RAW_PATH = ROOT / 'telemetry' / 'raw' / 'discovery.jsonl'
OUT_PATH = ROOT / 'telemetry' / 'aggregates' / 'latest_discovery.json'
DEFAULT_CLOUD_QWEN_PATTERNS = [r'^(qwen|qwq|qvq)(-|$)', r'^codeqwen']


def parse_model_ids(payload: Any) -> List[str]:
    ids: List[str] = []
    if isinstance(payload, dict) and isinstance(payload.get('data'), list):
        for item in payload['data']:
            if isinstance(item, dict) and item.get('id'):
                ids.append(str(item['id']))
    elif isinstance(payload, dict) and isinstance(payload.get('models'), list):
        for item in payload['models']:
            if isinstance(item, dict) and item.get('id'):
                ids.append(str(item['id']))
            elif isinstance(item, str):
                ids.append(item)
    elif isinstance(payload, list):
        ids.extend(str(item) for item in payload if isinstance(item, str))
    return ids


def _selected_sites(site_profiles: Dict[str, Any], site: Optional[str]) -> List[Dict[str, Any]]:
    rows = list(site_profiles.get('sites', []))
    if not site:
        return rows
    selected = [row for row in rows if str(row.get('site')) == site]
    if not selected:
        raise SystemExit(f'unknown site: {site}')
    return selected


def _model_include_patterns(site_cfg: Dict[str, Any]) -> List[str]:
    patterns = list(site_cfg.get('model_include_patterns', []))
    if patterns:
        return patterns
    site_name = str(site_cfg.get('site', ''))
    base_url = str(site_cfg.get('base_url', '')).lower()
    if site_name == 'cloud' and 'dashscope' in base_url:
        return list(DEFAULT_CLOUD_QWEN_PATTERNS)
    return []


def _filter_model_ids(model_ids: List[str], site_cfg: Dict[str, Any]) -> List[str]:
    patterns = _model_include_patterns(site_cfg)
    if not patterns:
        return model_ids
    compiled = [re.compile(p, re.IGNORECASE) for p in patterns]
    kept: List[str] = []
    for model_id in model_ids:
        if any(p.search(model_id) for p in compiled):
            kept.append(model_id)
    return kept


def discover(
    site_profiles_path: str | Path = ROOT / 'registry' / 'site_profiles.json',
    registry_path: str | Path = ROOT / 'registry' / 'model_registry.json',
    site: Optional[str] = None,
    timeout_override: Optional[float] = None,
    out_path: str | Path = OUT_PATH,
) -> Dict[str, Any]:
    site_profiles = load_json(site_profiles_path)
    registry = load_json(registry_path)
    run_ts = utc_now_iso()
    result = {'schema_version': '2026-03-18', 'discovery_run_ts': run_ts, 'sites': []}

    for site_cfg in _selected_sites(site_profiles, site):
        site_name = str(site_cfg['site'])
        timeout_sec = float(timeout_override if timeout_override is not None else site_cfg.get('timeout_sec', 10))
        error = ''
        http_probe_ms = 0.0
        raw_model_ids: List[str] = []
        model_ids: List[str] = []
        ok = True
        try:
            url = normalize_base(site_cfg['base_url']) + site_cfg.get('models_path', '/models')
            resp = timed_request(url, headers=build_headers(site_cfg), timeout=timeout_sec)
            http_probe_ms = float(resp['elapsed_ms'])
            raw_model_ids = parse_model_ids(resp['payload'])
            model_ids = _filter_model_ids(raw_model_ids, site_cfg)
            if not model_ids:
                raise RuntimeError('no model ids returned by /v1/models after filtering')
        except Exception as exc:
            ok = False
            error = f"{type(exc).__name__}: {exc}"
            model_ids = []

        unique_ids = sorted(dict.fromkeys(model_ids))
        pairs = [
            {'id': str(model_id), 'canonical_id': normalize_model_id(str(model_id), registry)}
            for model_id in unique_ids
        ]
        record = {
            'ts': run_ts,
            'site': site_name,
            'probe_type': 'models_discovery',
            'ok': ok,
            'source': 'live:/models' if ok else 'unreachable',
            'models_api_reachable': ok,
            'http_probe_ms': round(http_probe_ms, 2),
            'error': error,
            'filter_patterns': _model_include_patterns(site_cfg),
            'raw_model_count': len(raw_model_ids),
            'models': pairs,
        }
        append_jsonl(RAW_PATH, record)
        result['sites'].append(
            {
                'ts': run_ts,
                'site': site_name,
                'base_url': site_cfg['base_url'],
                'source': 'live:/models' if ok else 'unreachable',
                'models_api_reachable': ok,
                'http_probe_ms': round(http_probe_ms, 2),
                'base_ping_ms': 0.0 if site_name == 'device' else float(site_cfg.get('base_ping_ms', http_probe_ms)),
                'filter_patterns': _model_include_patterns(site_cfg),
                'raw_model_count': len(raw_model_ids),
                'models': pairs,
                'error': error,
            }
        )

    save_json(out_path, result)
    return result


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Probe /v1/models to discover live model ids per site.')
    parser.add_argument('--site-profiles', default=str(ROOT / 'registry' / 'site_profiles.json'))
    parser.add_argument('--registry', default=str(ROOT / 'registry' / 'model_registry.json'))
    parser.add_argument('--site', default='', help='Optional single site to probe: cloud, edge, or device')
    parser.add_argument('--timeout', type=float, default=None, help='Optional timeout override in seconds')
    parser.add_argument('--out', default=str(OUT_PATH))
    args = parser.parse_args(argv)
    payload = discover(
        args.site_profiles,
        args.registry,
        site=args.site or None,
        timeout_override=args.timeout,
        out_path=args.out,
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
