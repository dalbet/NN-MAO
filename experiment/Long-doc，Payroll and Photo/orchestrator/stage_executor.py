from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import time
from typing import Any, Dict, List

from .providers import ProviderClient
from .mcp_stdio_client import MCPStdioClient
from .mcp_router import StageRoute


@dataclass
class StageExecutor:
    root: Path
    route: StageRoute
    mock: bool = False
    calls: List[Dict[str, Any]] = field(default_factory=list)
    _mcp_client: MCPStdioClient | None = None

    def close(self) -> None:
        if self._mcp_client is not None:
            self._mcp_client.close()
            self._mcp_client = None

    def _call_agent_edge(self, model: str, prompt: str, system: str = '', image_path: str = '') -> str:
        client = ProviderClient('edge', mock=self.mock)
        t0 = time.perf_counter()
        text = client.chat(model=model or self.route.model, prompt=prompt, system=system, image_path=image_path)
        duration_ms = round((time.perf_counter() - t0) * 1000, 3)
        self.calls.append({
            'kind': 'agent_edge',
            'site': 'edge',
            'model': model or self.route.model,
            'prompt': prompt,
            'image_path': image_path or None,
            'raw_calls': client.calls,
            'duration_ms': duration_ms,
            'response_preview': text[:200],
        })
        return text

    def _call_mcp(self, model: str, prompt: str, system: str = '', image_path: str = '') -> str:
        if self._mcp_client is None:
            self._mcp_client = MCPStdioClient(self.root, self.route.server)
        args: Dict[str, Any] = {'prompt': prompt}
        if system:
            args['system'] = system
        if image_path:
            args['image_path'] = image_path
        if model or self.route.model:
            args['model'] = model or self.route.model
        t0 = time.perf_counter()
        result = self._mcp_client.call_tool(self.route.tool, args)
        duration_ms = round((time.perf_counter() - t0) * 1000, 3)
        content = result.get('content', [])
        text = ''
        if content and isinstance(content, list):
            text = ''.join(item.get('text', '') for item in content if isinstance(item, dict))
        structured = result.get('structuredContent', {})
        self.calls.append({
            'kind': 'mcp',
            'server': self.route.server,
            'tool': self.route.tool,
            'site': self.route.site,
            'model': model or self.route.model,
            'prompt': prompt,
            'image_path': image_path or None,
            'structured': structured,
            'duration_ms': duration_ms,
            'response_preview': text[:200],
        })
        return text or structured.get('response', '')

    def chat(self, model: str, prompt: str, system: str = '', image_path: str = '') -> str:
        if self.route.target == 'agent_edge':
            return self._call_agent_edge(model, prompt, system=system, image_path=image_path)
        if self.route.target == 'mcp':
            return self._call_mcp(model, prompt, system=system, image_path=image_path)
        raise RuntimeError(f'Stage {self.route.stage_id} is local-only and should not call chat()')
