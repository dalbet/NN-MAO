from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from orchestrator.providers import ProviderClient


class ModelBridge:
    def __init__(self, provider_name: str, default_model: str, mock: bool = False) -> None:
        self.provider_name = provider_name
        self.default_model = default_model
        self.mock = mock

    def call_text(self, prompt: str, system: str = '', model: str = '') -> Dict[str, Any]:
        client = ProviderClient(self.provider_name, mock=self.mock)
        text = client.chat(model=model or self.default_model, prompt=prompt, system=system)
        return {
            'content': [{'type': 'text', 'text': text}],
            'isError': False,
            'structuredContent': {
                'provider': self.provider_name,
                'model': model or self.default_model,
                'response': text,
                'llm_calls': client.calls,
            },
        }

    def call_vision(self, image_path: str, prompt: str, system: str = '', model: str = '') -> Dict[str, Any]:
        client = ProviderClient(self.provider_name, mock=self.mock)
        text = client.chat(model=model or self.default_model, prompt=prompt, system=system, image_path=image_path)
        return {
            'content': [{'type': 'text', 'text': text}],
            'isError': False,
            'structuredContent': {
                'provider': self.provider_name,
                'model': model or self.default_model,
                'image_path': image_path,
                'response': text,
                'llm_calls': client.calls,
            },
        }
