#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from planner.candidate_builder import build_candidates
from planner.explain import confidence_from_evidence, summarize_plan
from planner.search import search_best_plan
from planner.stage_parser import build_task_graph
from runtime.common import load_json, save_json


def _site_observations(discovery: Dict[str, Any], aggregates: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for site_row in discovery.get('sites', []):
        site = str(site_row.get('site', ''))
        models = [str(x.get('id', '')) for x in site_row.get('models', []) if x.get('id')]
        best_model = ''
        best_e2e = 0.0
        best_ttft = 0.0
        best_tps = 0.0
        best_score = None
        for model_row in site_row.get('models', []):
            canonical_id = str(model_row.get('canonical_id') or model_row.get('id') or '')
            if not canonical_id:
                continue
            agg = aggregates.get(f'{site}::{canonical_id}', {})
            e2e = float(agg.get('p50_e2e_ms', 0.0) or 0.0)
            ttft = float(agg.get('p50_ttft_ms', 0.0) or 0.0)
            tps = float(agg.get('p50_output_tps', 0.0) or 0.0)
            if e2e <= 0 and ttft <= 0 and tps <= 0:
                continue
            score = (1.0 if e2e > 0 else 0.0, -e2e if e2e > 0 else 0.0, -ttft if ttft > 0 else 0.0, tps)
            if best_score is None or score > best_score:
                best_score = score
                best_model = str(model_row.get('id', canonical_id))
                best_e2e = e2e
                best_ttft = ttft
                best_tps = tps
        out.append({
            'site': site,
            'models_api_reachable': bool(site_row.get('models_api_reachable', False)),
            'http_probe_ms': float(site_row.get('http_probe_ms', 0.0) or 0.0),
            'error': str(site_row.get('error', '') or ''),
            'models': models,
            'source': str(site_row.get('source', '') or ''),
            'best_probe_model': best_model,
            'best_e2e_ms': best_e2e,
            'best_ttft_ms': best_ttft,
            'best_output_tps': best_tps,
        })
    return out


def plan(request: Dict[str, Any], registry_path: str | Path, site_profiles_path: str | Path, policy_path: str | Path, discovery_path: str | Path, aggregates_path: str | Path, stage_library_path: str | Path | None = None) -> Dict[str, Any]:
    registry = load_json(registry_path)
    site_profiles = load_json(site_profiles_path)
    policy = load_json(policy_path)
    discovery = load_json(discovery_path) if Path(discovery_path).exists() else {'sites': []}
    if not isinstance(discovery, dict) or 'sites' not in discovery:
        discovery = {'sites': []}
    aggregates = load_json(aggregates_path) if Path(aggregates_path).exists() else {}
    stage_library = None
    if stage_library_path and Path(stage_library_path).exists():
        stage_library = load_json(stage_library_path)
    stages, task_signals, task_notes, task_graph_meta = build_task_graph(request, stage_library)
    stage_rows = [
        {
            'id': stage.id,
            'kind': stage.kind,
            'internal_name': stage.internal_name,
            'display_name': stage.display_name,
            'requirements': stage.requirements,
            'hard_constraints': stage.hard_constraints,
            'notes': stage.notes,
            'model_profile': stage.model_profile,
            'llm_need': stage.llm_need,
            'data_size_hint': stage.data_size_hint,
            'parents': stage.parents,
            'subtask_type': stage.subtask_type,
            'proposal_source': stage.proposal_source,
            'llm_rationale': stage.llm_rationale,
            'output_form': stage.output_form,
            'output_privacy': stage.output_privacy,
            'output_volume': stage.output_volume,
        }
        for stage in stages
    ]
    candidates = build_candidates(discovery, registry, aggregates, site_profiles, policy)
    states = search_best_plan(stage_rows, candidates, policy) if candidates else []
    ranked = []
    for state in states[: int(policy.get('search', {}).get('alternatives', 3))]:
        avg_components = {key: (value / max(len(stage_rows), 1)) for key, value in state.components_sum.items()}
        ranked.append({'score': round(state.score, 6), 'assignments': state.assignments, 'components': {k: round(v, 6) for k, v in avg_components.items()}, 'transitions': state.transitions, 'confidence': confidence_from_evidence(state.evidence_levels)})
    best = ranked[0] if ranked else {'score': 0.0, 'assignments': [], 'components': {}, 'transitions': 0, 'confidence': '低', 'components': {}}
    site_observations = _site_observations(discovery, aggregates)
    explanation_text = summarize_plan(best, ranked[1:], task_notes, site_observations, {'stages': stage_rows, 'edges': task_graph_meta.get('edges', []), 'validator': task_graph_meta.get('validator', {}), 'source': task_graph_meta.get('source', '')})
    return {'planner_version': '2026-03-20', 'task': request.get('task', ''), 'task_signals': task_signals, 'task_notes': task_notes, 'task_graph': {'stages': stage_rows, 'edges': task_graph_meta.get('edges', []), 'topology': task_graph_meta.get('topology', []), 'source': task_graph_meta.get('source', ''), 'validator': task_graph_meta.get('validator', {}), 'llm': task_graph_meta.get('llm', {})}, 'site_observations': site_observations, 'discovery': discovery, 'best_plan': best, 'alternatives': ranked[1:], 'explanation_text': explanation_text}


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--request', default='')
    parser.add_argument('--registry', required=True)
    parser.add_argument('--site-profiles', required=True)
    parser.add_argument('--policy', required=True)
    parser.add_argument('--discovery', required=True)
    parser.add_argument('--aggregates', required=True)
    parser.add_argument('--stage-library', default='')
    parser.add_argument('--out', default='')
    args = parser.parse_args(argv)
    request = load_json(args.request)
    payload = plan(request, args.registry, args.site_profiles, args.policy, args.discovery, args.aggregates, args.stage_library or None)
    if args.out:
        save_json(args.out, payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
