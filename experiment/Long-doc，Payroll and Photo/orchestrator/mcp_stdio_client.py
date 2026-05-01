from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from .utils import read_json


class MCPStdioClient:
    def __init__(self, root: Path, server_alias: str) -> None:
        self.root = root
        catalog = read_json(root / 'config' / 'mcp_servers.json')['servers']
        if server_alias not in catalog:
            raise KeyError(f'Unknown MCP server alias: {server_alias}')
        self.server_alias = server_alias
        self.config = catalog[server_alias]
        self.proc: Optional[subprocess.Popen[str]] = None
        self._request_id = 0

    def start(self) -> None:
        if self.proc is not None:
            return
        env = os.environ.copy()
        for key in self.config.get('env_keys', []):
            if key in os.environ:
                env[key] = os.environ[key]
        cmd = [self.config['command'], *self.config.get('args', [])]
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(self.root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'stage-runner', 'version': '0.1.0'}})
        self._notify('notifications/initialized', {})

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.terminate()
            self.proc.wait(timeout=1)
        except Exception:
            self.proc.kill()
        finally:
            self.proc = None

    def _notify(self, method: str, params: Dict[str, Any]) -> None:
        if self.proc is None or self.proc.stdin is None:
            raise RuntimeError('MCP process not started')
        payload = {'jsonrpc': '2.0', 'method': method, 'params': params}
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()

    def _rpc(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError('MCP process not started')
        self._request_id += 1
        req_id = self._request_id
        payload = {'jsonrpc': '2.0', 'id': req_id, 'method': method, 'params': params}
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                err = ''
                if self.proc.stderr:
                    err = self.proc.stderr.read()
                raise RuntimeError(f'MCP server {self.server_alias} closed unexpectedly. stderr={err}')
            msg = json.loads(line)
            if msg.get('id') == req_id:
                if 'error' in msg:
                    raise RuntimeError(f'MCP error from {self.server_alias}: {msg["error"]}')
                return msg.get('result', {})

    def call_tool(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        self.start()
        return self._rpc('tools/call', {'name': tool, 'arguments': arguments})
