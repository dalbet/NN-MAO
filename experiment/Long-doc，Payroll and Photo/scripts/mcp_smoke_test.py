from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_MAP = {
    ('reasoning', 'cloud'): ROOT / 'mcp_servers' / 'cloud_reasoning_server.py',
    ('reasoning', 'edge'): ROOT / 'mcp_servers' / 'edge_reasoning_server.py',
    ('reasoning', 'device'): ROOT / 'mcp_servers' / 'device_reasoning_server.py',
    ('vision', 'cloud'): ROOT / 'mcp_servers' / 'cloud_vision_server.py',
    ('vision', 'edge'): ROOT / 'mcp_servers' / 'edge_vision_server.py',
    ('vision', 'device'): ROOT / 'mcp_servers' / 'device_vision_server.py',
    ('local', 'payroll'): ROOT / 'mcp_servers' / 'local_workflow_server.py',
}


def rpc(proc: subprocess.Popen, payload: dict) -> dict:
    assert proc.stdin and proc.stdout
    proc.stdin.write(json.dumps(payload) + '\n')
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit('Usage: python scripts/mcp_smoke_test.py <reasoning|vision|local> <cloud|edge|device|payroll>')

    key = (sys.argv[1], sys.argv[2])
    script = SERVER_MAP[key]
    env = dict(**__import__('os').environ)
    env['MCP_MOCK'] = '1'

    proc = subprocess.Popen(
        ['python3', str(script)],
        cwd=str(ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        print('initialize =>', rpc(proc, {
            'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
            'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'smoke', 'version': '0.1'}}
        }))
        print('tools/list =>', rpc(proc, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}}))
        if key[0] == 'reasoning':
            print('tools/call =>', rpc(proc, {
                'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                'params': {'name': 'reasoning_chat', 'arguments': {'prompt': '请给出一句测试响应'}}
            }))
        elif key[0] == 'vision':
            img = ROOT / 'examples' / 'dummy.png'
            img.write_bytes(b'')
            print('tools/call =>', rpc(proc, {
                'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                'params': {'name': 'vision_understand', 'arguments': {'image_path': str(img), 'prompt': '这张图里有什么？'}}
            }))
        else:
            print('tools/call =>', rpc(proc, {
                'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                'params': {'name': 'inspect_payroll_directory', 'arguments': {'csv_dir': '工资表'}}
            }))
    finally:
        proc.kill()


if __name__ == '__main__':
    main()
