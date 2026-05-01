#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple, Set

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from planner.candidate_builder import build_candidates, Candidate
from planner.cost_model import check_hard_constraints, stage_component_scores, weighted_score
from planner.explain import summarize_plan
from planner.planner_main import plan
from planner.stage_parser import build_task_graph
from runtime.aggregate_metrics import aggregate
from runtime.common import load_json, save_json
from runtime.discover_models import discover
from runtime.probe_text import probe_pairs

FIXED_PROBE_PROMPT = '请用中文介绍你自己，限制在三到五句话，每句话简短清晰。'


def build_request(args: argparse.Namespace) -> Dict[str, Any]:
    if args.request:
        return load_json(args.request)
    return {'task': args.task}


def _reset_runtime_state() -> None:
    files = [
        ROOT / 'telemetry' / 'raw' / 'discovery.jsonl',
        ROOT / 'telemetry' / 'raw' / 'text_probe.jsonl',
        ROOT / 'telemetry' / 'aggregates' / 'latest_discovery.json',
        ROOT / 'telemetry' / 'aggregates' / 'latest_by_site_model.json',
        ROOT / 'telemetry' / 'aggregates' / 'latest_by_site.json',
    ]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == '.jsonl':
            path.write_text('', encoding='utf-8')
        else:
            path.write_text('{}\n', encoding='utf-8')


def _live_only_candidates(candidates: Sequence[Candidate]) -> List[Candidate]:
    return [cand for cand in candidates if str(cand.evidence.get('discovery_source', '')).startswith('live')]


def _live_pairs_from_discovery(discovery: Dict[str, Any]) -> Set[Tuple[str, str]]:
    live: Set[Tuple[str, str]] = set()
    for site_row in discovery.get('sites', []):
        if not str(site_row.get('source', '')).startswith('live'):
            continue
        site = str(site_row.get('site', ''))
        for model_row in site_row.get('models', []):
            model_id = str(model_row.get('id', ''))
            if model_id:
                live.add((site, model_id))
    return live


def _apply_site_probe_caps(pairs: Sequence[Tuple[str, str]], cloud_cap: int = 3, edge_cap: int = 999, device_cap: int = 999) -> List[Tuple[str, str]]:
    caps = {'cloud': max(int(cloud_cap), 0), 'edge': max(int(edge_cap), 0), 'device': max(int(device_cap), 0)}
    kept: List[Tuple[str, str]] = []
    counts: Dict[str, int] = {'cloud': 0, 'edge': 0, 'device': 0}
    for site, model in pairs:
        cap = caps.get(site, 999)
        if counts.get(site, 0) >= cap:
            continue
        kept.append((site, model))
        counts[site] = counts.get(site, 0) + 1
    return kept


def _probe_scope_summary(pairs: Sequence[Tuple[str, str]], discovery: Dict[str, Any]) -> Dict[str, Any]:
    by_site: Dict[str, List[str]] = {}
    for site, model in pairs:
        by_site.setdefault(site, []).append(model)
    discovered_by_site: Dict[str, List[str]] = {}
    for site_row in discovery.get('sites', []):
        site = str(site_row.get('site', ''))
        discovered_by_site[site] = [str(x.get('id', '')) for x in site_row.get('models', []) if x.get('id')]
    out_sites: Dict[str, Any] = {}
    for site in sorted(set(list(discovered_by_site.keys()) + list(by_site.keys()))):
        out_sites[site] = {
            'discovered_live_models': discovered_by_site.get(site, []),
            'discovered_live_count': len(discovered_by_site.get(site, [])),
            'probe_models': by_site.get(site, []),
            'probe_count': len(by_site.get(site, [])),
        }
    return {
        'mode': '站点级轻量发现 + 阶段级候选文本探测',
        'text_probe_prompt': FIXED_PROBE_PROMPT,
        'cloud_probe_cap': 3,
        'sites': out_sites,
    }


def _stage_shortlist(
    request: Dict[str, Any],
    discovery: Dict[str, Any],
    registry_path: str | Path,
    site_profiles_path: str | Path,
    policy_path: str | Path,
    stage_library_path: str | Path,
    per_stage_probes: int,
) -> List[Tuple[str, str]]:
    registry = load_json(registry_path)
    site_profiles = load_json(site_profiles_path)
    policy = load_json(policy_path)
    stage_library = None
    if stage_library_path:
        stage_path = Path(stage_library_path)
        if stage_path.exists():
            stage_library = load_json(stage_path)
    stages, _, _, _ = build_task_graph(request, stage_library)
    stage_rows = [
        {
            'id': stage.id,
            'kind': stage.kind,
            'requirements': stage.requirements,
            'notes': stage.notes,
            'data_size_hint': stage.data_size_hint,
            'parents': stage.parents,
            'subtask_type': stage.subtask_type,
        }
        for stage in stages
    ]
    candidates = _live_only_candidates(build_candidates(discovery, registry, {}, site_profiles, policy))
    wanted: List[Tuple[str, str]] = []
    seen = set()
    for stage in stage_rows:
        ranked: List[Tuple[float, Candidate]] = []
        for cand in candidates:
            allowed, _failures = check_hard_constraints(stage, cand, policy)
            if not allowed:
                continue
            comps = stage_component_scores(stage, cand, policy)
            ranked.append((weighted_score(comps, policy), cand))
        ranked.sort(key=lambda item: item[0], reverse=True)
        for _, cand in ranked[: max(per_stage_probes, 1)]:
            pair = (cand.site, cand.model_id)
            if pair not in seen:
                seen.add(pair)
                wanted.append(pair)
    return wanted


def _augment_site_observations(payload: Dict[str, Any], discovery: Dict[str, Any], probe_targets: Sequence[Tuple[str, str]], probed_rows: Sequence[Dict[str, Any]]) -> None:
    discovered_by_site: Dict[str, List[str]] = {}
    for site_row in discovery.get('sites', []):
        site = str(site_row.get('site', ''))
        discovered_by_site[site] = [str(x.get('id', '')) for x in site_row.get('models', []) if x.get('id')]
    targets_by_site: Dict[str, List[str]] = {}
    for site, model_id in probe_targets:
        targets_by_site.setdefault(site, []).append(model_id)
    measured_by_site: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for row in probed_rows:
        site = str(row.get('site', ''))
        model_id = str(row.get('model_id', ''))
        if not site or not model_id:
            continue
        measured_by_site.setdefault(site, {})[model_id] = row
    for obs in payload.get('site_observations', []):
        site = str(obs.get('site', ''))
        discovered = discovered_by_site.get(site, [])
        targets = targets_by_site.get(site, [])
        measured_rows = measured_by_site.get(site, {})
        obs['discovered_live_models'] = discovered
        obs['discovered_live_count'] = len(discovered)
        obs['probed_models'] = targets
        obs['probed_model_count'] = len(targets)
        obs['probed_model_metrics'] = [
            {
                'model_id': model_id,
                'ok': bool(measured_rows.get(model_id, {}).get('ok', False)),
                'ttft_ms': float(measured_rows.get(model_id, {}).get('ttft_ms', 0.0) or 0.0),
                'e2e_ms': float(measured_rows.get(model_id, {}).get('e2e_ms', 0.0) or 0.0),
                'output_tps': float(measured_rows.get(model_id, {}).get('output_tps', 0.0) or 0.0),
                'error': str(measured_rows.get(model_id, {}).get('error', '') or ''),
            }
            for model_id in targets
        ]
        obs['unprobed_live_model_count'] = max(len(discovered) - len(targets), 0)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='先发现在线模型，再探测候选，再做阶段级规划。')
    parser.add_argument('--task', default='')
    parser.add_argument('--request', default='')
    parser.add_argument('--site-profiles', default=str(ROOT / 'registry' / 'site_profiles.json'))
    parser.add_argument('--registry', default=str(ROOT / 'registry' / 'model_registry.json'))
    parser.add_argument('--policy', default=str(ROOT / 'registry' / 'policy_defaults.json'))
    parser.add_argument('--stage-library', default=str(ROOT / 'planner' / 'stage_library.json'))
    parser.add_argument('--out', default='')
    parser.add_argument('--probe-timeout', type=float, default=None)
    parser.add_argument('--per-stage-probes', type=int, default=2)
    parser.add_argument('--cloud-probe-cap', type=int, default=3)
    parser.add_argument('--skip-probes', action='store_true')
    args, _unknown = parser.parse_known_args(argv)
    if not args.task and not args.request:
        parser.error('provide --task or --request')

    _reset_runtime_state()
    request = build_request(args)
    discovery = discover(args.site_profiles, args.registry)

    probe_targets = _stage_shortlist(
        request=request,
        discovery=discovery,
        registry_path=args.registry,
        site_profiles_path=args.site_profiles,
        policy_path=args.policy,
        stage_library_path=args.stage_library,
        per_stage_probes=args.per_stage_probes,
    )
    live_pairs = _live_pairs_from_discovery(discovery)
    probe_targets = [pair for pair in probe_targets if pair in live_pairs]
    probe_targets = _apply_site_probe_caps(probe_targets, cloud_cap=args.cloud_probe_cap)

    probed_rows: List[Dict[str, Any]] = []
    if not args.skip_probes and probe_targets:
        probed_rows = probe_pairs(
            pairs=probe_targets,
            prompt=FIXED_PROBE_PROMPT,
            timeout=args.probe_timeout,
            site_profiles_path=args.site_profiles,
            registry_path=args.registry,
            discovery_path=ROOT / 'telemetry' / 'aggregates' / 'latest_discovery.json',
            allow_custom_probe_prompt=False,
        )

    aggregate(ROOT / 'telemetry' / 'raw')
    payload = plan(
        request,
        registry_path=args.registry,
        site_profiles_path=args.site_profiles,
        policy_path=args.policy,
        discovery_path=ROOT / 'telemetry' / 'aggregates' / 'latest_discovery.json',
        aggregates_path=ROOT / 'telemetry' / 'aggregates' / 'latest_by_site_model.json',
        stage_library_path=args.stage_library,
    )
    payload['probe_scope'] = _probe_scope_summary(probe_targets, discovery)
    payload['planner_contract'] = {
        'discovery_runs_per_invocation': 1,
        'analysis_uses_single_discovery_snapshot': True,
        'site_level_light_discovery': True,
        'stage_level_candidate_probe': True,
        'stage_level_assignment': True,
        'dag_task_graph': True,
        'optional_llm_proposal': True,
        'rule_validator_enabled': True,
        'requires_live_model_ids_for_probe': True,
        'probe_prompt_is_fixed_health_prompt': True,
        'current_build_has_only_text_health_probe': True,
        'text_probe_uses_slightly_larger_fixed_prompt': True,
        'vision_audio_probe_should_be_added_per_stage_later': True,
        'uses_only_current_invocation_telemetry': True,
    }
    payload['probe_targets'] = [{'site': site, 'model_id': model_id} for site, model_id in probe_targets]
    payload['probed_rows'] = probed_rows
    _augment_site_observations(payload, discovery, probe_targets, probed_rows)
    payload['explanation_text'] = summarize_plan(
        payload.get('best_plan', {}),
        payload.get('alternatives', []),
        payload.get('task_notes', []),
        payload.get('site_observations', []),
        payload.get('task_graph', {}),
    )

    if args.out:
        save_json(args.out, payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
