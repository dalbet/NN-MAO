#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from runtime.common import (
    ROOT,
    append_jsonl,
    build_headers,
    get_model_entry,
    load_json,
    normalize_base,
    normalize_model_id,
    timed_request,
    timed_stream_first_token,
    utc_now_iso,
)

DEFAULT_PROMPT = '请用中文介绍你自己，限制在三到五句话，每句话简短清晰。'
RAW_PATH = ROOT / 'telemetry' / 'raw' / 'text_probe.jsonl'


def supports_text(model_entry: Dict[str, Any]) -> bool:
    return 'text' in model_entry.get('official', {}).get('modalities_in', [])


def _build_live_index(discovery: Dict[str, Any]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    index: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for site_row in discovery.get('sites', []):
        source = str(site_row.get('source', ''))
        if not source.startswith('live'):
            continue
        site_name = str(site_row.get('site', ''))
        site_models: Dict[str, Dict[str, Any]] = {}
        for model_row in site_row.get('models', []):
            model_id = str(model_row.get('id', ''))
            if model_id:
                site_models[model_id] = dict(model_row)
        index[site_name] = site_models
    return index


def _extract_completion_tokens(payload: Dict[str, Any]) -> float:
    usage = payload.get('usage', {}) if isinstance(payload, dict) else {}
    try:
        return float(usage.get('completion_tokens', 0.0) or 0.0)
    except Exception:
        return 0.0


def _fixed_probe_prompt(site_cfg: Dict[str, Any]) -> str:
    return str(site_cfg.get('text_probe', {}).get('prompt') or DEFAULT_PROMPT)


def _alias_candidates(model_id: str) -> List[str]:
    raw = str(model_id or '').strip()
    if not raw:
        return []
    out: List[str] = []

    def add(x: str) -> None:
        x = x.strip()
        if x and x not in out:
            out.append(x)

    add(raw)
    lower = raw.lower()
    add(lower)

    if raw.endswith('-latest'):
        add(raw[:-7])
    if lower.endswith('-latest'):
        add(lower[:-7])

    # strip dated suffixes like -2025-07-15, -2025-04, -20250428
    patterns = [
        r'^(.*?)-20\d{2}-\d{2}-\d{2}$',
        r'^(.*?)-20\d{2}-\d{2}$',
        r'^(.*?)-20\d{6}$',
        r'^(.*?)-20\d{4}$',
        r'^(.*?)-\d{4}$',
    ]
    for base in list(out):
        for pat in patterns:
            m = re.match(pat, base)
            if m:
                add(m.group(1))

    # strip organization prefix if present
    for base in list(out):
        if '/' in base:
            add(base.split('/')[-1])

    return out


def _resolve_requested_live_model(requested_model: str, live_models: Dict[str, Dict[str, Any]], registry: Dict[str, Any]) -> Tuple[Optional[str], str]:
    requested_model = str(requested_model or '').strip()
    if not requested_model:
        return None, 'empty requested model'
    if requested_model in live_models:
        return requested_model, 'exact'

    requested_canonical = normalize_model_id(requested_model, registry)
    canonical_matches = [
        model_id for model_id, row in live_models.items()
        if normalize_model_id(str(row.get('canonical_id') or model_id), registry) == requested_canonical
    ]
    if len(canonical_matches) == 1:
        return canonical_matches[0], 'canonical'
    if len(canonical_matches) > 1:
        return sorted(canonical_matches)[0], 'canonical-ambiguous-first'

    candidate_aliases = _alias_candidates(requested_model)
    for alias in candidate_aliases:
        if alias in live_models:
            return alias, 'alias-exact'
        lower_matches = [model_id for model_id in live_models if model_id.lower() == alias.lower()]
        if len(lower_matches) == 1:
            return lower_matches[0], 'alias-casefold'

    live_alias_index: Dict[str, List[str]] = {}
    for model_id in live_models:
        for alias in _alias_candidates(model_id):
            live_alias_index.setdefault(alias.lower(), []).append(model_id)
    for alias in candidate_aliases:
        hits = live_alias_index.get(alias.lower(), [])
        if len(hits) == 1:
            return hits[0], 'alias-derived'
        if len(hits) > 1:
            return sorted(hits)[0], 'alias-derived-ambiguous-first'

    return None, 'not-live'


def _error_record(site: str, model: str, registry: Dict[str, Any], prompt: str, allow_custom_probe_prompt: bool, error: str, live_models: Dict[str, Dict[str, Any]], severity: str = 'error') -> Dict[str, Any]:
    return {
        'ts': utc_now_iso(),
        'site': site,
        'model_id': model,
        'canonical_id': normalize_model_id(model, registry),
        'probe_type': 'text_short',
        'ok': False,
        'severity': severity,
        'source': 'live:text_probe',
        'error': error,
        'e2e_ms': 0.0,
        'ttft_ms': 0.0,
        'ttft_source': 'unavailable',
        'completion_tokens': 0.0,
        'output_tps': 0.0,
        'prompt_preview': '',
        'requested_prompt_preview': str(prompt or '')[:80],
        'used_fixed_probe_prompt': not allow_custom_probe_prompt,
    }


def probe_one(
    site: str,
    model: str,
    prompt: str = DEFAULT_PROMPT,
    timeout: float = 20.0,
    site_profiles_path: str | Path = ROOT / 'registry' / 'site_profiles.json',
    registry_path: str | Path = ROOT / 'registry' / 'model_registry.json',
    discovery_path: str | Path = ROOT / 'telemetry' / 'aggregates' / 'latest_discovery.json',
    allow_custom_probe_prompt: bool = False,
) -> Dict[str, Any]:
    site_profiles = load_json(site_profiles_path)
    registry = load_json(registry_path)
    discovery = load_json(discovery_path)
    sites_by_name = {str(row['site']): row for row in site_profiles.get('sites', [])}
    site_cfg = sites_by_name.get(site)
    if not site_cfg:
        raise SystemExit(f'unknown site: {site}')

    live_index = _build_live_index(discovery)
    live_models = live_index.get(site, {})
    if not live_models:
        record = _error_record(
            site=site,
            model=model,
            registry=registry,
            prompt=prompt,
            allow_custom_probe_prompt=allow_custom_probe_prompt,
            error=f'no live-discovered models for site={site}; run discover_models.py first and make sure /v1/models is reachable',
            live_models=live_models,
            severity='error',
        )
        append_jsonl(RAW_PATH, record)
        return record

    resolved_model, resolution = _resolve_requested_live_model(model, live_models, registry)
    if not resolved_model:
        record = _error_record(
            site=site,
            model=model,
            registry=registry,
            prompt=prompt,
            allow_custom_probe_prompt=allow_custom_probe_prompt,
            error=f'model {model} not in current live /v1/models for site={site}; skipped this probe',
            live_models=live_models,
            severity='warning',
        )
        record['requested_model_id'] = model
        record['resolution'] = 'skipped-not-live'
        append_jsonl(RAW_PATH, record)
        return record

    canonical_id = normalize_model_id(str(live_models[resolved_model].get('canonical_id') or resolved_model), registry)
    model_entry = get_model_entry(registry, canonical_id)
    if not supports_text(model_entry):
        record = _error_record(
            site=site,
            model=resolved_model,
            registry=registry,
            prompt=prompt,
            allow_custom_probe_prompt=allow_custom_probe_prompt,
            error=f'model {resolved_model} does not support text input according to model_registry/inferred priors',
            live_models=live_models,
            severity='warning',
        )
        record['requested_model_id'] = model
        record['resolution'] = resolution
        append_jsonl(RAW_PATH, record)
        return record

    probe_cfg = site_cfg.get('text_probe', {})
    max_tokens = int(probe_cfg.get('max_tokens', 12))
    url = normalize_base(site_cfg['base_url']) + site_cfg.get('chat_path', '/chat/completions')
    effective_prompt = str(prompt or '').strip() if allow_custom_probe_prompt else _fixed_probe_prompt(site_cfg)
    if not effective_prompt:
        effective_prompt = DEFAULT_PROMPT
    base_body = {
        'model': resolved_model,
        'messages': [{'role': 'user', 'content': effective_prompt}],
        'max_tokens': max_tokens,
        'temperature': 0,
    }

    ok = True
    error = ''
    e2e_ms = 0.0
    ttft_ms = 0.0
    output_tps = 0.0
    completion_tokens = 0.0
    ttft_source = 'unavailable'
    try:
        stream_body = dict(base_body)
        stream_body['stream'] = True
        stream_result = timed_stream_first_token(url, headers=build_headers(site_cfg), body=stream_body, timeout=float(timeout))
        if float(stream_result.get('ttft_ms', 0.0)) > 0:
            ttft_ms = float(stream_result['ttft_ms'])
            ttft_source = 'stream_first_token'

        body = dict(base_body)
        body['stream'] = False
        resp = timed_request(url, method='POST', headers=build_headers(site_cfg), body=body, timeout=float(timeout))
        payload = resp['payload'] if isinstance(resp['payload'], dict) else {}
        e2e_ms = float(resp['elapsed_ms'])
        completion_tokens = _extract_completion_tokens(payload)

        if ttft_ms <= 0:
            usage = payload.get('usage', {}) if isinstance(payload, dict) else {}
            usage_ttft = float(usage.get('first_token_latency_ms', 0.0) or payload.get('first_token_latency_ms', 0.0) or 0.0)
            if usage_ttft > 0:
                ttft_ms = usage_ttft
                ttft_source = 'provider_usage_field'

        decode_ms = max(e2e_ms - ttft_ms, 0.0)
        if completion_tokens > 0 and decode_ms > 1.0:
            output_tps = completion_tokens / max(decode_ms / 1000.0, 0.001)
        elif completion_tokens > 0 and e2e_ms > 1.0:
            output_tps = completion_tokens / max(e2e_ms / 1000.0, 0.001)
    except Exception as exc:
        ok = False
        error = f"{type(exc).__name__}: {exc}"

    record = {
        'ts': utc_now_iso(),
        'site': site,
        'model_id': resolved_model,
        'requested_model_id': model,
        'resolution': resolution,
        'canonical_id': canonical_id,
        'probe_type': 'text_short',
        'ok': ok,
        'severity': 'info' if ok else 'error',
        'source': 'live:text_probe',
        'error': error,
        'e2e_ms': round(e2e_ms, 2),
        'ttft_ms': round(ttft_ms, 2),
        'ttft_source': ttft_source,
        'completion_tokens': round(completion_tokens, 2),
        'output_tps': round(output_tps, 2),
        'prompt_preview': effective_prompt[:80],
        'requested_prompt_preview': str(prompt or '')[:80],
        'used_fixed_probe_prompt': not allow_custom_probe_prompt,
    }
    append_jsonl(RAW_PATH, record)
    return record


def probe_pairs(
    pairs: Sequence[Tuple[str, str]],
    prompt: str = DEFAULT_PROMPT,
    timeout: Optional[float] = None,
    site_profiles_path: str | Path = ROOT / 'registry' / 'site_profiles.json',
    registry_path: str | Path = ROOT / 'registry' / 'model_registry.json',
    discovery_path: str | Path = ROOT / 'telemetry' / 'aggregates' / 'latest_discovery.json',
    allow_custom_probe_prompt: bool = False,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    site_profiles = load_json(site_profiles_path)
    sites_by_name = {str(row['site']): row for row in site_profiles.get('sites', [])}
    for site, model in pairs:
        site_timeout = timeout
        if site_timeout is None:
            site_timeout = float(sites_by_name.get(site, {}).get('text_probe', {}).get('timeout_sec', 20))
        rows.append(
            probe_one(
                site=site,
                model=model,
                prompt=prompt,
                timeout=float(site_timeout),
                site_profiles_path=site_profiles_path,
                registry_path=registry_path,
                discovery_path=discovery_path,
                allow_custom_probe_prompt=allow_custom_probe_prompt,
            )
        )
    return rows


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--site-profiles', default=str(ROOT / 'registry' / 'site_profiles.json'))
    parser.add_argument('--registry', default=str(ROOT / 'registry' / 'model_registry.json'))
    parser.add_argument('--discovery', default=str(ROOT / 'telemetry' / 'aggregates' / 'latest_discovery.json'))
    parser.add_argument('--site', default='')
    parser.add_argument('--model', default='')
    parser.add_argument('--prompt', default=DEFAULT_PROMPT)
    parser.add_argument('--timeout', type=float, default=None)
    parser.add_argument('--allow-custom-probe-prompt', action='store_true')
    args, _unknown = parser.parse_known_args(argv)

    if args.site and args.model:
        site_profiles = load_json(args.site_profiles)
        sites_by_name = {str(row['site']): row for row in site_profiles.get('sites', [])}
        site_timeout = args.timeout
        if site_timeout is None:
            site_timeout = float(sites_by_name.get(args.site, {}).get('text_probe', {}).get('timeout_sec', 20))
        row = probe_one(
            site=args.site,
            model=args.model,
            prompt=args.prompt,
            timeout=float(site_timeout),
            site_profiles_path=args.site_profiles,
            registry_path=args.registry,
            discovery_path=args.discovery,
            allow_custom_probe_prompt=args.allow_custom_probe_prompt,
        )
        print(row)
        return 0

    discovery = load_json(args.discovery)
    pairs: List[Tuple[str, str]] = []
    for site_row in discovery.get('sites', []):
        if not str(site_row.get('source', '')).startswith('live'):
            continue
        site = str(site_row['site'])
        for model_row in site_row.get('models', []):
            model_id = str(model_row.get('id', ''))
            if model_id:
                pairs.append((site, model_id))
    rows = probe_pairs(
        pairs,
        prompt=args.prompt,
        timeout=args.timeout,
        site_profiles_path=args.site_profiles,
        registry_path=args.registry,
        discovery_path=args.discovery,
        allow_custom_probe_prompt=args.allow_custom_probe_prompt,
    )
    print({'count': len(rows)})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
