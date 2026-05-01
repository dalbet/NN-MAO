from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Any

from .utils import read_json


@dataclass
class Route:
    site: str
    provider: str
    model: str
    allow_cloud: bool


def load_routes(root: Path) -> Dict[str, Dict[str, Any]]:
    return read_json(root / 'config' / 'stage_routes.json')


def resolve_route(root: Path, task_id: str, stage_id: str) -> Route:
    routes = load_routes(root)
    task_routes = routes.get(task_id, {})
    raw = task_routes.get(stage_id)
    if raw is None:
        raise KeyError(f'No route found for task={task_id}, stage={stage_id}')
    return Route(
        site=str(raw['site']),
        provider=str(raw['provider']),
        model=str(raw['model']),
        allow_cloud=bool(raw.get('allow_cloud', True)),
    )
