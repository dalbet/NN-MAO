from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from mcp_servers.base_stdio_mcp import BaseStdioMCPServer
from stages.payroll import inspect_schema_local, execute_and_report_local
from stages.longdoc import parse_and_scan_local
from orchestrator.stage_executor import StageExecutor
from orchestrator.mcp_router import resolve_stage_route
from orchestrator.utils import read_json


server = BaseStdioMCPServer(name='local-workflow-mcp')


def _mk_context() -> Dict[str, Any]:
    return {
        'root': ROOT_DIR,
        'task': {'task_group': 'strict_privacy', 'task_text': '', 'artifacts': {}},
        'policy': {'min_group_size': 5},
        'artifacts': {},
    }


def inspect_payroll(arguments: Dict[str, Any]) -> Dict[str, Any]:
    context = _mk_context()
    context['task']['artifacts'] = {
        'csv_dir': arguments.get('csv_dir', '工资表'),
        'file_pattern': arguments.get('file_pattern', '*.csv'),
    }
    exec_ = StageExecutor(ROOT_DIR, route=resolve_stage_route(ROOT_DIR, 'payroll_avg_salary', 'inspect_schema_local'), mock=True)
    try:
        result = inspect_schema_local(context, exec_, model='')
    finally:
        exec_.close()
    return {
        'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False, indent=2)}],
        'isError': False,
        'structuredContent': result,
    }


def execute_payroll(arguments: Dict[str, Any]) -> Dict[str, Any]:
    context = _mk_context()
    context['task']['artifacts'] = {
        'csv_dir': arguments.get('csv_dir', '工资表'),
        'file_pattern': arguments.get('file_pattern', '*.csv'),
    }
    context['codegen_plan'] = {
        'department_column': arguments['department_column'],
        'salary_column': arguments['salary_column'],
        'cleaning_steps': arguments.get('cleaning_steps', ['strip_currency', 'remove_commas', 'to_float']),
    }
    exec_ = StageExecutor(ROOT_DIR, route=resolve_stage_route(ROOT_DIR, 'payroll_avg_salary', 'execute_and_report_local'), mock=True)
    try:
        result = execute_and_report_local(context, exec_, model='')
    finally:
        exec_.close()
    return {
        'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False, indent=2)}],
        'isError': False,
        'structuredContent': result,
    }


def parse_longdoc(arguments: Dict[str, Any]) -> Dict[str, Any]:
    context = {
        'root': ROOT_DIR,
        'task': {'artifacts': {'doc_path': arguments['doc_path']}},
        'artifacts': {},
    }
    exec_ = StageExecutor(ROOT_DIR, route=resolve_stage_route(ROOT_DIR, 'longdoc_review', 'parse_and_scan_local'), mock=True)
    try:
        result = parse_and_scan_local(context, exec_, model='')
    finally:
        exec_.close()
    return {
        'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False, indent=2)}],
        'isError': False,
        'structuredContent': result,
    }


def get_stage_route(arguments: Dict[str, Any]) -> Dict[str, Any]:
    task_id = str(arguments['task_id'])
    stage_id = str(arguments['stage_id'])
    profile = str(arguments.get('profile', 'default'))
    route = resolve_stage_route(ROOT_DIR, task_id, stage_id, profile=profile)
    route_obj = {
        'task_id': task_id,
        'stage_id': stage_id,
        'profile': profile,
        'target': route.target,
        'site': route.site,
        'server': route.server,
        'tool': route.tool,
        'model': route.model,
        'local_tool': route.local_tool,
        'note': route.note,
    }
    return {
        'content': [{'type': 'text', 'text': json.dumps(route_obj, ensure_ascii=False, indent=2)}],
        'isError': False,
        'structuredContent': route_obj,
    }


def list_route_profiles(arguments: Dict[str, Any]) -> Dict[str, Any]:
    profiles = read_json(ROOT_DIR / 'config' / 'mcp_route_profiles.json')['profiles']
    out = {'profiles': sorted(profiles.keys())}
    return {
        'content': [{'type': 'text', 'text': json.dumps(out, ensure_ascii=False, indent=2)}],
        'isError': False,
        'structuredContent': out,
    }


server.register_tool(
    name='inspect_payroll_directory',
    description='Inspect a local payroll directory, summarize CSV headers and sample rows without uploading raw full-table data.',
    input_schema={
        'type': 'object',
        'properties': {
            'csv_dir': {'type': 'string'},
            'file_pattern': {'type': 'string'},
        },
        'required': ['csv_dir'],
    },
    handler=inspect_payroll,
)

server.register_tool(
    name='execute_payroll_statistics',
    description='Execute local payroll statistics on multiple CSV files using a chosen department column and salary column.',
    input_schema={
        'type': 'object',
        'properties': {
            'csv_dir': {'type': 'string'},
            'file_pattern': {'type': 'string'},
            'department_column': {'type': 'string'},
            'salary_column': {'type': 'string'},
            'cleaning_steps': {'type': 'array', 'items': {'type': 'string'}},
        },
        'required': ['csv_dir', 'department_column', 'salary_column'],
    },
    handler=execute_payroll,
)

server.register_tool(
    name='parse_longdoc_local',
    description='Parse a local long document and run a lightweight sensitivity scan before any model routing.',
    input_schema={
        'type': 'object',
        'properties': {'doc_path': {'type': 'string'}},
        'required': ['doc_path'],
    },
    handler=parse_longdoc,
)

server.register_tool(
    name='get_stage_route',
    description='Return the configured site/MCP route for a given task stage and route profile.',
    input_schema={
        'type': 'object',
        'properties': {
            'task_id': {'type': 'string'},
            'stage_id': {'type': 'string'},
            'profile': {'type': 'string'},
        },
        'required': ['task_id', 'stage_id'],
    },
    handler=get_stage_route,
)

server.register_tool(
    name='list_route_profiles',
    description='List available route profiles defined in config/mcp_route_profiles.json.',
    input_schema={
        'type': 'object',
        'properties': {},
    },
    handler=list_route_profiles,
)


if __name__ == '__main__':
    server.serve_forever()
