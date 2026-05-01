from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from .mcp_router import parse_override_map, resolve_stage_route
from .utils import read_json


def load_task(root: Path, task_path: str) -> Dict[str, Any]:
    return read_json(root / task_path)


def build_plan(root: Path, task: Dict[str, Any], profile: str = 'default', override_items: Optional[list[str]] = None) -> List[Dict[str, Any]]:
    plan: List[Dict[str, Any]] = []
    task_id = str(task['task_id'])
    overrides = parse_override_map(override_items or []) if override_items else {}
    for stage in task['stages']:
        stage_id = str(stage['id'])
        route = resolve_stage_route(root, task_id, stage_id, profile=profile, overrides=overrides)
        plan.append({
            'stage': stage_id,
            'site': route.site,
            'target': route.target,
            'server': route.server,
            'tool': route.tool,
            'local_tool': route.local_tool,
            'provider': 'edge' if route.target == 'agent_edge' else route.server or route.local_tool or route.site,
            'model': route.model,
            'profile': route.profile,
            'note': route.note,
        })
    return plan
