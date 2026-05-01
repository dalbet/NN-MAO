from __future__ import annotations

import base64
import json
import os
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Dict


class ProviderClient:
    def __init__(self, provider_name: str, mock: bool = False) -> None:
        self.provider_name = provider_name
        self.mock = mock
        self.base_url = os.getenv(f'{provider_name.upper()}_API_BASE_URL', '').rstrip('/')
        self.api_key = os.getenv(f'{provider_name.upper()}_API_KEY', '')
        self.calls: list[dict[str, Any]] = []

    def _http_timeout_s(self) -> int:
        """Connect+read timeout for OpenAI-compatible HTTP. Long cloud prompts (e.g. longdoc) often need >120s."""
        specific = os.getenv(f'{self.provider_name.upper()}_HTTP_TIMEOUT_S')
        general = os.getenv('PROVIDER_HTTP_TIMEOUT_S', '300')
        return int(specific or general)

    def _should_mock(self) -> bool:
        return self.mock or not self.base_url

    def _estimate_tokens(self, text: str) -> int:
        if not text:
            return 0
        return max(1, len(text) // 4)

    def chat(self, model: str, prompt: str, system: str = '', image_path: str = '') -> str:
        call_record: dict[str, Any] = {
            'provider': self.provider_name,
            'model': model,
            'has_image': bool(image_path),
            'prompt_preview': prompt[:120],
        }

        if self._should_mock():
            text = self._mock_response(model=model, prompt=prompt, system=system)
            pin = self._estimate_tokens(prompt + system)
            pout = self._estimate_tokens(text)
            call_record['usage'] = {
                'prompt_tokens': pin,
                'completion_tokens': pout,
                'total_tokens': pin + pout,
            }
            call_record['usage_estimated'] = True
            self.calls.append(call_record)
            return text

        messages: list[dict[str, Any]] = []
        if system:
            messages.append({'role': 'system', 'content': system})

        if image_path:
            p = Path(image_path)
            if p.exists():
                encoded = base64.b64encode(p.read_bytes()).decode('utf-8')
                messages.append({
                    'role': 'user',
                    'content': [
                        {'type': 'text', 'text': prompt},
                        {'type': 'image_url', 'image_url': {'url': f'data:image/png;base64,{encoded}'}}
                    ],
                })
            else:
                messages.append({'role': 'user', 'content': prompt})
        else:
            messages.append({'role': 'user', 'content': prompt})

        use_stream = os.getenv('PROVIDER_STREAM', '1') == '1'
        body: dict[str, Any] = {
            'model': model,
            'messages': messages,
            'temperature': 0.2,
            'stream': use_stream,
        }
        if use_stream:
            body['stream_options'] = {'include_usage': True}
        payload = json.dumps(body).encode('utf-8')

        timeout_s = self._http_timeout_s()
        req = urllib.request.Request(
            url=f'{self.base_url}/chat/completions',
            data=payload,
            method='POST',
            headers={
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {self.api_key}',
            },
        )
        try:
            resp = urllib.request.urlopen(req, timeout=timeout_s)
        except urllib.error.HTTPError as e:
            body = ''
            try:
                body = e.read().decode('utf-8', errors='replace')[:800]
            except Exception:
                pass
            raise RuntimeError(
                f'Provider HTTP {e.code} (provider={self.provider_name}, '
                f'base_url={self.base_url}, model={model}): {body or e}'
            ) from e
        except Exception as e:
            raise RuntimeError(f'Provider HTTP request failed (provider={self.provider_name}, base_url={self.base_url}): {e}') from e

        try:
            if use_stream:
                content, usage = self._consume_sse(resp)
            else:
                raw = json.loads(resp.read().decode('utf-8'))
                content = raw['choices'][0]['message']['content']
                usage = raw.get('usage')
        finally:
            resp.close()

        if isinstance(usage, dict):
            call_record['usage'] = {
                'prompt_tokens': usage.get('prompt_tokens'),
                'completion_tokens': usage.get('completion_tokens'),
                'total_tokens': usage.get('total_tokens'),
            }
        self.calls.append(call_record)
        return content

    @staticmethod
    def _consume_sse(resp: Any) -> tuple[str, dict[str, Any] | None]:
        """Read an OpenAI-compatible SSE stream, return (full_content, usage_dict | None)."""
        parts: list[str] = []
        usage: dict[str, Any] | None = None
        for raw_line in resp:
            line = raw_line.decode('utf-8', errors='replace').rstrip('\r\n')
            if not line.startswith('data:'):
                continue
            data = line[len('data:'):].strip()
            if data == '[DONE]':
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            for choice in chunk.get('choices') or []:
                delta = choice.get('delta') or {}
                text = delta.get('content')
                if text:
                    parts.append(text)
            if chunk.get('usage'):
                usage = chunk['usage']
        return ''.join(parts), usage

    def _mock_response(self, model: str, prompt: str, system: str = '') -> str:
        prompt_lower = prompt.lower()
        if 'schema' in prompt_lower or '字段' in prompt or '统计方案' in prompt:
            return (
                f'[mock:{self.provider_name}/{model}]\n'
                '建议使用 pandas 读取本地工资表，清洗 salary 字段后按 department 分组求平均。'
            )
        if '图片理解' in prompt or '题面' in prompt or '识别' in prompt:
            return f'[mock:{self.provider_name}/{model}] 识别结果：这是一道一元一次方程求解题，题面为 2x + 3 = 11。'
        # 审阅类 prompt 常含「校验」「合规校验」等，必须在「解题/求解」mock 之前匹配，否则会误返回数学题。
        if (
            '审阅' in prompt
            or '摘要' in prompt
            or '风险点' in prompt
            or '制度文档' in prompt
            or '内部制度' in prompt
        ):
            return f'[mock:{self.provider_name}/{model}] 文档摘要：主要描述内部制度流程、审批边界和执行约束。风险点：权限控制与留痕不足。'
        # 不要用单独的「校验」匹配数学题：合规/审计场景高频误触。
        if '解题' in prompt or '求解' in prompt:
            return f'[mock:{self.provider_name}/{model}] 先移项得到 2x = 8，再除以 2 得 x = 4，代回原式校验成立。'
        return f'[mock:{self.provider_name}/{model}] {prompt[:200]}'
