from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from .utils import read_json


@dataclass
class StageRoute:
    task_id: str
    stage_id: str
    target: str  # local | agent_edge | mcp
    site: str
    model: str = ''
    server: str = ''
    tool: str = ''
    local_tool: str = ''
    note: str = ''
    profile: str = 'default'
    # When true, longdoc parse_and_scan_local sends full document text to this stage's MCP (e.g. edge full preprocess).
    longdoc_full_preprocess: bool = False


def _load_profiles(root: Path) -> Dict[str, Any]:
    return read_json(root / 'config' / 'mcp_route_profiles.json')['profiles']


def _parse_override(value: str) -> Dict[str, str]:
    if value == 'agent_edge':
        return {'target': 'agent_edge', 'site': 'edge'}
    if value.startswith('local:'):
        _, local_tool = value.split(':', 1)
        return {'target': 'local', 'site': 'edge', 'local_tool': local_tool}
    # server.tool:model or server.tool
    model = ''
    spec = value
    if ':' in value:
        spec, model = value.rsplit(':', 1)
    if '.' not in spec:
        raise ValueError(f'Override must be agent_edge, local:<tool>, or <server>.<tool>[:model], got: {value}')
    server, tool = spec.split('.', 1)
    site = 'cloud' if server.startswith('cloud') else 'device' if server.startswith('device') else 'edge'
    return {'target': 'mcp', 'site': site, 'server': server, 'tool': tool, 'model': model}


def parse_override_map(items: list[str]) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for item in items:
        if '=' not in item or '.' not in item.split('=')[0]:
            raise ValueError(f'Override must look like task.stage=value, got: {item}')
        left, right = item.split('=', 1)
        out[left] = _parse_override(right)
    return out


def resolve_stage_route(root: Path, task_id: str, stage_id: str, profile: str = 'default', overrides: Optional[Dict[str, Dict[str, str]]] = None) -> StageRoute:
    profiles = _load_profiles(root)
    base = profiles.get('default', {})
    selected = profiles.get(profile, {})

    merged: Dict[str, Any] = {}
    if task_id in base and stage_id in base[task_id]:
        merged.update(base[task_id][stage_id])
    if task_id in selected and stage_id in selected[task_id]:
        merged.update(selected[task_id][stage_id])

    key = f'{task_id}.{stage_id}'
    if overrides and key in overrides:
        merged.update(overrides[key])

    if not merged:
        raise KeyError(f'No MCP route found for task={task_id}, stage={stage_id}, profile={profile}')

    full_pp = merged.get('longdoc_full_preprocess', False)
    if isinstance(full_pp, str):
        full_pp = full_pp.strip().lower() in ('1', 'true', 'yes')

    return StageRoute(
        task_id=task_id,
        stage_id=stage_id,
        target=str(merged['target']),
        site=str(merged['site']),
        model=str(merged.get('model', '')),
        server=str(merged.get('server', '')),
        tool=str(merged.get('tool', '')),
        local_tool=str(merged.get('local_tool', '')),
        note=str(merged.get('note', '')),
        profile=profile,
        longdoc_full_preprocess=bool(full_pp),
    )
