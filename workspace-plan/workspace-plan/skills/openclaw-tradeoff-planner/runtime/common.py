from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding='utf-8')


def append_jsonl(path: str | Path, record: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_jsonl(path: str | Path) -> List[Dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def walk_jsonl(root: str | Path) -> List[Path]:
    root = Path(root)
    if not root.exists():
        return []
    return sorted(root.rglob('*.jsonl'))


def utc_now_iso() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(value)))


def percentile(values: List[float], q: float) -> float:
    if not values:
        return 0.0
    values = sorted(float(v) for v in values)
    if len(values) == 1:
        return values[0]
    idx = (len(values) - 1) * q
    lo = int(idx)
    hi = min(lo + 1, len(values) - 1)
    if lo == hi:
        return values[lo]
    frac = idx - lo
    return values[lo] * (1.0 - frac) + values[hi] * frac


def interpolate_env(value: str) -> str:
    out = value
    for key, env_value in os.environ.items():
        token = '${' + key + '}'
        if token in out:
            out = out.replace(token, env_value)
    return out


def build_headers(site_cfg: Dict[str, Any]) -> Dict[str, str]:
    headers = {'Accept': 'application/json'}
    for key, value in site_cfg.get('headers', {}).items():
        headers[str(key)] = interpolate_env(str(value))
    api_key_env = site_cfg.get('api_key_env')
    if api_key_env and api_key_env in os.environ and 'Authorization' not in headers:
        headers['Authorization'] = f"Bearer {os.environ[api_key_env]}"
    return headers


def normalize_base(base_url: str) -> str:
    return str(base_url).rstrip('/')


def timed_request(url: str, method: str = 'GET', headers: Optional[Dict[str, str]] = None, body: Optional[Dict[str, Any]] = None, timeout: float = 10.0) -> Dict[str, Any]:
    data = None
    req_headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        req_headers.setdefault('Content-Type', 'application/json')
    req = urllib.request.Request(url=url, data=data, method=method, headers=req_headers)
    start = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode('utf-8')
        elapsed_ms = (time.perf_counter() - start) * 1000.0
    payload = json.loads(raw) if raw else {}
    return {'elapsed_ms': elapsed_ms, 'payload': payload}


def timed_stream_first_token(url: str, headers: Optional[Dict[str, str]] = None, body: Optional[Dict[str, Any]] = None, timeout: float = 10.0) -> Dict[str, Any]:
    data = json.dumps(body or {}).encode('utf-8')
    req_headers = dict(headers or {})
    req_headers.setdefault('Content-Type', 'application/json')
    req_headers.setdefault('Accept', 'text/event-stream')
    req = urllib.request.Request(url=url, data=data, method='POST', headers=req_headers)
    start = time.perf_counter()
    first_token_ms = 0.0
    saw_event = False
    event_count = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        while True:
            line = resp.readline()
            if not line:
                break
            stripped = line.decode('utf-8', errors='ignore').strip()
            if not stripped or not stripped.startswith('data:'):
                continue
            data_part = stripped[5:].strip()
            if data_part == '[DONE]':
                break
            event_count += 1
            try:
                payload = json.loads(data_part)
            except json.JSONDecodeError:
                continue
            choices = payload.get('choices') if isinstance(payload, dict) else None
            if not isinstance(choices, list) or not choices:
                continue
            delta = choices[0].get('delta', {}) if isinstance(choices[0], dict) else {}
            content = delta.get('content')
            if content is None:
                continue
            if isinstance(content, list):
                has_token = any(bool(part.get('text') or part.get('content')) for part in content if isinstance(part, dict))
            else:
                has_token = bool(content)
            if has_token:
                first_token_ms = (time.perf_counter() - start) * 1000.0
                saw_event = True
                break
    return {'ttft_ms': first_token_ms, 'saw_event': saw_event, 'event_count': event_count}




def infer_compute_strength(model_id: str, model_entry: Optional[Dict[str, Any]] = None) -> float:
    entry = model_entry or {}
    prior = entry.get('capability_prior', {}) if isinstance(entry, dict) else {}
    if 'compute_strength' in prior:
        try:
            return clamp(float(prior['compute_strength']))
        except Exception:
            pass

    mid = str(model_id or '').lower()
    score = 0.45

    import re
    size_match = re.search(r'(\d+(?:\.\d+)?)b', mid)
    if size_match:
        size_b = float(size_match.group(1))
        if size_b >= 70:
            score = max(score, 0.94)
        elif size_b >= 30:
            score = max(score, 0.80)
        elif size_b >= 14:
            score = max(score, 0.62)
        elif size_b >= 7:
            score = max(score, 0.42)
        elif size_b >= 4:
            score = max(score, 0.28)
        else:
            score = max(score, 0.16)

    if any(tok in mid for tok in ['max', '旗舰', 'ultra']):
        score = max(score, 0.96)
    if any(tok in mid for tok in ['plus', 'pro', 'thinking', 'r1', 'reason']):
        score = max(score, 0.82)
    if any(tok in mid for tok in ['flash', 'mini', 'turbo']):
        score = min(max(score - 0.12, 0.12), 0.78)

    fam = str(entry.get('official', {}).get('family', '')).lower() if isinstance(entry, dict) else ''
    if 'coder' in fam:
        score = max(score, 0.62)
    if 'omni' in fam:
        score = max(score, 0.70)

    return clamp(score)

def normalize_model_id(model_id: str, registry: Dict[str, Any]) -> str:
    if model_id in registry.get('models', {}):
        return model_id
    aliases = registry.get('aliases', {})
    if model_id in aliases:
        return aliases[model_id]
    if model_id.endswith('-latest'):
        candidate = model_id[:-7]
        if candidate in registry.get('models', {}):
            return candidate
    parts = model_id.split('-')
    if len(parts) >= 4 and all(part.isdigit() for part in parts[-3:]):
        candidate = '-'.join(parts[:-3])
        if candidate in registry.get('models', {}):
            return candidate
    return model_id


def infer_model_entry(model_id: str) -> Dict[str, Any]:
    mid = model_id.lower()
    vision = any(tok in mid for tok in ['vl', 'vision', 'ocr'])
    audio = 'audio' in mid or 'omni' in mid or 'speech' in mid
    omni = 'omni' in mid
    coder = 'coder' in mid or 'code' in mid
    long_ctx = 'long' in mid
    reasoning = any(tok in mid for tok in ['qwq', 'r1', 'reason', 'max', 'plus'])
    flash = 'flash' in mid or 'mini' in mid

    cap = {
        'reasoning': 0.62,
        'planning': 0.58,
        'tool_use': 0.42,
        'coding': 0.35,
        'vision': 0.0,
        'ocr': 0.0,
        'audio_understanding': 0.0,
        'multimodal_fusion': 0.0,
        'long_context': 0.35,
        'realtime': 0.35,
        'cost_efficiency': 0.50,
        'safety_alignment': 0.55,
        'compute_strength': 0.45,
    }
    official = {
        'family': 'inferred_live_model',
        'modalities_in': ['text'],
        'modalities_out': ['text'],
        'supports_thinking': False,
        'supports_non_thinking': True,
        'deployment_notes': 'inferred from live-discovered model id pattern',
    }
    if reasoning:
        cap['reasoning'] = 0.82
        cap['planning'] = 0.76
    if flash:
        cap['realtime'] = 0.72
        cap['cost_efficiency'] = 0.82
        cap['reasoning'] = max(cap['reasoning'] - 0.10, 0.0)
    if vision:
        official['modalities_in'] = ['text', 'image']
        cap['vision'] = 0.88
        cap['ocr'] = 0.72 if 'ocr' not in mid else 0.96
        cap['multimodal_fusion'] = 0.80
    if audio:
        official['modalities_in'] = sorted(set(official['modalities_in'] + ['audio']))
        cap['audio_understanding'] = 0.86
        cap['multimodal_fusion'] = max(cap['multimodal_fusion'], 0.84)
    if omni:
        official['modalities_in'] = ['text', 'image', 'audio', 'video']
        official['modalities_out'] = ['text', 'audio']
        cap['vision'] = max(cap['vision'], 0.76)
        cap['audio_understanding'] = max(cap['audio_understanding'], 0.90)
        cap['multimodal_fusion'] = 0.94
    if coder:
        cap['coding'] = 0.95
        cap['tool_use'] = 0.88
    if long_ctx:
        cap['long_context'] = 0.96
    cap['compute_strength'] = infer_compute_strength(model_id, {'official': official, 'capability_prior': cap})
    return {'official': official, 'capability_prior': cap, 'inferred': True}


def get_model_entry(registry: Dict[str, Any], model_id_or_canonical: str) -> Dict[str, Any]:
    entry = registry.get('models', {}).get(model_id_or_canonical)
    if entry:
        return entry
    canonical = normalize_model_id(model_id_or_canonical, registry)
    entry = registry.get('models', {}).get(canonical)
    if entry:
        return entry
    return infer_model_entry(model_id_or_canonical)


def price_floor(model_entry: Dict[str, Any]) -> float:
    price = model_entry.get('official', {}).get('price_floor_cny_per_mtok', {})
    if isinstance(price, dict) and price:
        return min(float(v) for v in price.values())
    try:
        return float(price)
    except Exception:
        return 0.0
