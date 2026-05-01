from __future__ import annotations

import os
from typing import Dict, Any

from mcp_servers.base_stdio_mcp import BaseStdioMCPServer
from mcp_servers.model_bridge import ModelBridge


def make_reasoning_server(server_name: str, provider_name: str, default_model_env: str, default_model_fallback: str) -> BaseStdioMCPServer:
    default_model = os.getenv(default_model_env, default_model_fallback)
    mock = os.getenv('MCP_MOCK', '0') == '1'
    bridge = ModelBridge(provider_name=provider_name, default_model=default_model, mock=mock)
    server = BaseStdioMCPServer(name=server_name)

    def handler(arguments: Dict[str, Any]) -> Dict[str, Any]:
        return bridge.call_text(
            prompt=str(arguments.get('prompt', '')),
            system=str(arguments.get('system', '')),
            model=str(arguments.get('model', '')),
        )

    server.register_tool(
        name='reasoning_chat',
        description=f'Use the {provider_name} reasoning/text model to solve planning, code generation, or summary tasks.',
        input_schema={
            'type': 'object',
            'properties': {
                'prompt': {'type': 'string', 'description': 'User prompt to send to the reasoning model.'},
                'system': {'type': 'string', 'description': 'Optional system prompt.'},
                'model': {'type': 'string', 'description': 'Optional model override.'},
            },
            'required': ['prompt'],
        },
        handler=handler,
    )
    return server


def make_vision_server(server_name: str, provider_name: str, default_model_env: str, default_model_fallback: str) -> BaseStdioMCPServer:
    default_model = os.getenv(default_model_env, default_model_fallback)
    mock = os.getenv('MCP_MOCK', '0') == '1'
    bridge = ModelBridge(provider_name=provider_name, default_model=default_model, mock=mock)
    server = BaseStdioMCPServer(name=server_name)

    def handler(arguments: Dict[str, Any]) -> Dict[str, Any]:
        return bridge.call_vision(
            image_path=str(arguments.get('image_path', '')),
            prompt=str(arguments.get('prompt', '请理解图片内容。')),
            system=str(arguments.get('system', '')),
            model=str(arguments.get('model', '')),
        )

    server.register_tool(
        name='vision_understand',
        description=f'Use the {provider_name} vision model to understand images, OCR text, or parse problem statements.',
        input_schema={
            'type': 'object',
            'properties': {
                'image_path': {'type': 'string', 'description': 'Absolute or workspace-relative image path.'},
                'prompt': {'type': 'string', 'description': 'Question or extraction instruction for the image.'},
                'system': {'type': 'string', 'description': 'Optional system prompt.'},
                'model': {'type': 'string', 'description': 'Optional model override.'},
            },
            'required': ['image_path', 'prompt'],
        },
        handler=handler,
    )
    return server
