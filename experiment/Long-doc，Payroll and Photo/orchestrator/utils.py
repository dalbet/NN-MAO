import json
import re
from pathlib import Path
from typing import Any, Dict


def read_json(path: str | Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_json(path: str | Path, obj: Any) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')


def load_env_file(path: str | Path = '.env', *, override: bool = False) -> None:
    """Load KEY=value into os.environ. Empty values are skipped. If override=False (default), do not replace keys already set in the environment (typical for generic dotenv). If override=True, keys from this file replace existing values — use for project .env so local shell exports do not silently win over the workspace file."""
    p = Path(path)
    if not p.exists():
        return
    env = __import__('os').environ
    for line in p.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        if not key or not value:
            continue
        if override or key not in env:
            env[key] = value


def extract_json_object(text: str) -> Dict[str, Any]:
    text = text.strip()
    if not text:
        raise ValueError('Empty text cannot be parsed as JSON')

    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    candidates = fenced + re.findall(r"(\{.*\})", text, flags=re.DOTALL)
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError(f'No JSON object found in text: {text[:200]}')
