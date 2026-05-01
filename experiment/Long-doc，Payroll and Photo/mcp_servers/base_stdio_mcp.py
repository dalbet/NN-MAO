from __future__ import annotations

import json
import sys
from typing import Any, Callable, Dict, List

JSON = Dict[str, Any]
ToolHandler = Callable[[Dict[str, Any]], Dict[str, Any]]


class BaseStdioMCPServer:
    def __init__(self, name: str, version: str = '0.1.0', protocol_version: str = '2025-06-18') -> None:
        self.name = name
        self.version = version
        self.protocol_version = protocol_version
        self.tools: Dict[str, Dict[str, Any]] = {}
        self.handlers: Dict[str, ToolHandler] = {}

    def register_tool(self, name: str, description: str, input_schema: Dict[str, Any], handler: ToolHandler) -> None:
        self.tools[name] = {
            'name': name,
            'description': description,
            'inputSchema': input_schema,
        }
        self.handlers[name] = handler

    def _success(self, request_id: Any, result: Dict[str, Any]) -> None:
        payload = {'jsonrpc': '2.0', 'id': request_id, 'result': result}
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + '\n')
        sys.stdout.flush()

    def _error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        payload: Dict[str, Any] = {
            'jsonrpc': '2.0',
            'id': request_id,
            'error': {'code': code, 'message': message},
        }
        if data is not None:
            payload['error']['data'] = data
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + '\n')
        sys.stdout.flush()

    def _handle_initialize(self, request_id: Any, params: Dict[str, Any]) -> None:
        self._success(request_id, {
            'protocolVersion': params.get('protocolVersion', self.protocol_version),
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': self.name, 'version': self.version},
        })

    def _handle_tools_list(self, request_id: Any, params: Dict[str, Any]) -> None:
        self._success(request_id, {'tools': list(self.tools.values())})

    def _handle_tools_call(self, request_id: Any, params: Dict[str, Any]) -> None:
        name = params.get('name')
        arguments = params.get('arguments') or {}
        if name not in self.handlers:
            self._error(request_id, -32601, f'Unknown tool: {name}')
            return
        try:
            result = self.handlers[name](arguments)
            self._success(request_id, result)
        except Exception as exc:  # pragma: no cover - defensive
            self._error(request_id, -32000, f'Tool execution failed: {exc}')

    def _handle_ping(self, request_id: Any) -> None:
        self._success(request_id, {})

    def serve_forever(self) -> None:
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError as exc:
                self._error(None, -32700, f'Parse error: {exc}')
                continue

            if isinstance(msg, list):
                for item in msg:
                    self._dispatch(item)
            else:
                self._dispatch(msg)

    def _dispatch(self, msg: JSON) -> None:
        method = msg.get('method')
        request_id = msg.get('id')
        params = msg.get('params') or {}

        if method == 'initialize':
            self._handle_initialize(request_id, params)
            return
        if method == 'notifications/initialized':
            return
        if method == 'ping':
            self._handle_ping(request_id)
            return
        if method == 'tools/list':
            self._handle_tools_list(request_id, params)
            return
        if method == 'tools/call':
            self._handle_tools_call(request_id, params)
            return
        self._error(request_id, -32601, f'Unknown method: {method}')
