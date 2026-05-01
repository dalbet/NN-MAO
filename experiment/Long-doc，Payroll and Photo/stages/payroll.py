from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Tuple

from orchestrator.providers import ProviderClient
from orchestrator.utils import extract_json_object

SPREADSHEET_EXTS = {'.csv', '.xlsx', '.xls', '.numbers'}
CSV_EXTS = {'.csv'}
FALLBACK_COLUMN_ALIASES = {
    'department': ['department', '部门', '部门名称', '所属部门', '一级部门', '二级部门'],
    'salary': ['salary', '工资', '月工资', '实发工资', '应发工资', '薪资', '税前工资', '税后工资'],
}


def _discover_csv_targets(root: Path, artifacts: Dict[str, Any]) -> Tuple[List[Path], Dict[str, Any]]:
    if artifacts.get('csv_paths'):
        targets = [root / rel for rel in artifacts['csv_paths']]
        mode = 'explicit_list'
        folder = None
    elif artifacts.get('csv_dir'):
        folder = root / artifacts['csv_dir']
        pattern = artifacts.get('file_pattern', '*.csv')
        targets = sorted([p for p in folder.glob(pattern) if p.is_file() and p.suffix.lower() in CSV_EXTS])
        mode = 'directory'
    elif artifacts.get('csv_path'):
        target = root / artifacts['csv_path']
        targets = [target]
        mode = 'single_file'
        folder = target.parent
    else:
        raise ValueError('artifacts must contain one of: csv_dir, csv_paths, csv_path')

    if not targets:
        raise FileNotFoundError('No CSV files found for payroll task')

    for path in targets:
        if not path.exists():
            raise FileNotFoundError(f'CSV file not found: {path}')
        if path.suffix.lower() not in CSV_EXTS:
            raise ValueError(f'Only CSV execution is supported currently: {path.name}')

    common_folder = folder if folder is not None else targets[0].parent
    folder_repr = str(common_folder.relative_to(root)) if common_folder.exists() and common_folder.is_relative_to(root) else str(common_folder)
    discovery = {
        'mode': mode,
        'folder': folder_repr,
        'target_files': [str(p.relative_to(root)) if p.is_relative_to(root) else str(p) for p in targets],
        'file_count': len(targets),
    }
    return targets, discovery


def _read_header_and_preview(csv_path: Path, max_rows: int = 2) -> Tuple[List[str], List[Dict[str, str]], int]:
    with csv_path.open('r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        fieldnames = [name.strip() for name in (reader.fieldnames or [])]
        preview_rows = []
        total_preview = 0
        for row in reader:
            if total_preview < max_rows:
                preview_rows.append({k.strip(): str(v).strip()[:80] for k, v in row.items() if k})
            total_preview += 1
            if total_preview >= max_rows:
                break
    return fieldnames, preview_rows, total_preview


def _fallback_detect_columns(columns: List[str]) -> Dict[str, str]:
    lowered = {col.lower(): col for col in columns}
    result: Dict[str, str] = {}
    for target, aliases in FALLBACK_COLUMN_ALIASES.items():
        for alias in aliases:
            if alias.lower() in lowered:
                result[target] = lowered[alias.lower()]
                break
    return result


def _is_known_department_column(col: str) -> bool:
    """Check if col matches any known department alias."""
    return col.lower() in {a.lower() for a in FALLBACK_COLUMN_ALIASES.get('department', [])}


def _coerce_plan_columns_to_union(plan_obj: Dict[str, Any], union_columns: List[str]) -> None:
    """Ensure department_column/salary_column are valid.

    Rules for department_column:
    - '__from_filename__' → keep as-is (department info lives in the filename)
    - Matches a known department alias AND is in union → keep
    - Is in union but NOT a known department alias → check if a real department
      column exists in union; if yes use that, otherwise fall back to __from_filename__
    - Not in union → try alias fallback, else __from_filename__
    """
    union = set(union_columns)
    fb = _fallback_detect_columns(union_columns)
    dept = str(plan_obj.get('department_column') or '').strip()
    sal = str(plan_obj.get('salary_column') or '').strip()
    fixed = False

    if dept == '__from_filename__':
        pass
    elif dept in union and _is_known_department_column(dept):
        pass
    elif fb.get('department') and fb['department'] in union:
        plan_obj['department_column'] = fb['department']
        fixed = True
    else:
        plan_obj['department_column'] = '__from_filename__'
        fixed = True

    if sal not in union:
        plan_obj['salary_column'] = fb.get('salary', sal or 'salary')
        fixed = True
    if not fixed:
        return
    notes = plan_obj.setdefault('notes', [])
    if not isinstance(notes, list):
        notes = []
        plan_obj['notes'] = notes
    notes.append('列名已与实际表头对齐（LLM 输出与 CSV 不一致时已回退到别名映射或 __from_filename__）。')


def inspect_schema_local(context: Dict[str, Any], provider: ProviderClient, model: str) -> Dict[str, Any]:
    root = context['root']
    artifacts = context['task']['artifacts']
    targets, discovery = _discover_csv_targets(root, artifacts)

    inspect_folder = root / discovery['folder'] if not Path(discovery['folder']).is_absolute() else Path(discovery['folder'])
    spreadsheet_files = sorted([
        p.name for p in inspect_folder.iterdir()
        if p.is_file() and p.suffix.lower() in SPREADSHEET_EXTS
    ]) if inspect_folder.exists() else []

    file_summaries = []
    union_columns = set()
    total_size = 0
    for path in targets:
        columns, preview_rows, preview_count = _read_header_and_preview(path)
        union_columns.update(columns)
        total_size += path.stat().st_size
        file_summaries.append({
            'file': path.name,
            'format': path.suffix.lower().lstrip('.'),
            'file_size_bytes': path.stat().st_size,
            'columns': columns,
            'preview_rows': preview_rows,
            'preview_row_count': preview_count,
            'fallback_detected_columns': _fallback_detect_columns(columns),
        })

    schema = {
        'mode': discovery['mode'],
        'folder': discovery['folder'],
        'spreadsheet_file_count': len(spreadsheet_files),
        'spreadsheet_files': spreadsheet_files,
        'target_csv_count': len(targets),
        'target_csv_files': [item['file'] for item in file_summaries],
        'total_size_bytes': total_size,
        'union_columns': sorted(union_columns),
        'file_summaries': file_summaries,
    }
    context['schema_info'] = schema
    context['csv_targets'] = targets
    return {
        'summary': f"已在本地完成文件检查：目录内共发现 {len(spreadsheet_files)} 个表格文件，其中目标 CSV 共 {len(targets)} 个；合并后识别到 {len(union_columns)} 个字段。",
        'schema_info': schema,
    }


def codegen(context: Dict[str, Any], provider: ProviderClient, model: str) -> Dict[str, Any]:
    schema = context['schema_info']
    artifacts = context['task'].get('artifacts', {})
    fallback = _fallback_detect_columns(schema['union_columns'])

    dept_column = fallback.get('department', '__from_filename__')
    salary_column = fallback.get('salary', 'salary')
    plan_obj: Dict[str, Any] = {
        'department_column': dept_column,
        'salary_column': salary_column,
        'cleaning_steps': ['strip_currency', 'remove_commas', 'to_float'],
        'confidence': 'medium' if fallback.get('salary') else 'low',
        'mode': 'information_extraction_then_model_analysis',
        'max_rows_for_model': int(artifacts.get('max_rows_for_model', 1200)),
        'notes': ['已切换为信息提取流程：先在本地抽取相关字段，再将抽取结果直接交给模型分析。'],
    }

    _coerce_plan_columns_to_union(plan_obj, schema['union_columns'])

    route_profile = str(context.get('route_profile', ''))
    edge_compute_result: Dict[str, Any] = {}
    if route_profile == 'payroll_rule_based_r1':
        targets: List[Path] = context.get('csv_targets') or _discover_csv_targets(context['root'], context['task']['artifacts'])[0]
        cleaning_steps = list(plan_obj.get('cleaning_steps', ['strip_currency', 'remove_commas', 'to_float']))
        (
            _rows,
            file_row_counts,
            skipped_files,
            parse_errors,
            _extracted_records,
            bucket,
        ) = _extract_records(
            targets=targets,
            department_column=str(plan_obj.get('department_column', 'department')).strip(),
            salary_column=str(plan_obj.get('salary_column', 'salary')).strip(),
            cleaning_steps=cleaning_steps,
        )
        dept_aggregates = [
            {
                'department': dept,
                'sample_count': len(salaries),
                'sum_salary': round(sum(salaries), 2),
            }
            for dept, salaries in sorted(bucket.items())
        ]
        route_obj = getattr(provider, 'route', None)
        can_llm = route_obj is None or getattr(route_obj, 'target', '') in ('mcp', 'agent_edge')
        if not can_llm:
            plan_obj.setdefault('notes', []).append(
                'codegen 路由为 local，无法调用边侧 chat；已用本地聚合结果作为 edge_computed_stats。'
                '请在 config/mcp_route_profiles.json 将 payroll_rule_based_r1.payroll_avg_salary.codegen 设为 edge MCP。'
            )
        if can_llm:
            prompt = (
                '你是工资数据处理助手。请根据各部门样本数和工资总和，计算各部门平均工资并只输出 JSON。\n'
                '输出格式：\n'
                '{\n'
                '  "stats": [{"department": "...", "avg_salary": 0.0, "dept_count": 0}],\n'
                '  "notes": ["..."]\n'
                '}\n'
                '规则：avg_salary = sum_salary / sample_count，保留两位小数；不得输出个人级信息。\n'
                f'输入聚合：{json.dumps(dept_aggregates, ensure_ascii=False)}\n'
            )
            edge_text = provider.chat(model=model, prompt=prompt, system='只输出 JSON。')
            try:
                parsed = extract_json_object(edge_text)
            except Exception:
                parsed = {}
            parsed_stats = parsed.get('stats') if isinstance(parsed, dict) else None
            if isinstance(parsed_stats, list) and parsed_stats:
                normalized = []
                for item in parsed_stats:
                    if not isinstance(item, dict):
                        continue
                    try:
                        normalized.append({
                            'department': str(item.get('department', '')).strip(),
                            'avg_salary': round(float(item.get('avg_salary', 0.0)), 2),
                            'dept_count': int(item.get('dept_count', 0)),
                        })
                    except Exception:
                        continue
                if normalized:
                    context['edge_computed_stats'] = normalized
        if 'edge_computed_stats' not in context:
            context['edge_computed_stats'] = [
                {
                    'department': dept,
                    'avg_salary': round(mean(salaries), 2),
                    'dept_count': len(salaries),
                }
                for dept, salaries in sorted(bucket.items())
            ]
            if can_llm:
                plan_obj.setdefault('notes', []).append('边侧 JSON 解析失败，已回退本地计算结果。')
        edge_compute_result = {
            'processed_files': file_row_counts,
            'skipped_files': skipped_files,
            'parse_errors_count': len(parse_errors),
            'edge_stats_count': len(context.get('edge_computed_stats') or []),
        }

    context['codegen_plan'] = plan_obj
    return {
        'summary': (
            '已基于本地 schema 生成信息提取与模型分析方案。'
            if route_profile != 'payroll_rule_based_r1'
            else '已完成本地信息提取计划，并在边侧完成数据处理计算。'
        ),
        'plan_text': json.dumps(plan_obj, ensure_ascii=False, indent=2),
        'plan': plan_obj,
        'edge_compute_result': edge_compute_result,
    }


def _clean_salary(raw: str, steps: List[str]) -> float:
    value = str(raw)
    if 'strip_currency' in steps:
        for token in ['￥', '$', '¥', '元']:
            value = value.replace(token, '')
    if 'remove_commas' in steps:
        value = value.replace(',', '')
    value = value.strip()
    return float(value)


def _extract_records(
    targets: List[Path],
    department_column: str,
    salary_column: str,
    cleaning_steps: List[str],
) -> Tuple[List[Dict[str, str]], Dict[str, int], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, List[float]]]:
    rows: List[Dict[str, str]] = []
    file_row_counts: Dict[str, int] = {}
    skipped_files: List[Dict[str, Any]] = []
    parse_errors: List[Dict[str, Any]] = []
    extracted_records: List[Dict[str, Any]] = []
    bucket: Dict[str, List[float]] = defaultdict(list)

    use_filename_as_dept = department_column == '__from_filename__'
    for csv_path in targets:
        with csv_path.open('r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            fieldnames = [name.strip() for name in (reader.fieldnames or [])]
            dept_col = department_column
            sal_col = salary_column
            if not use_filename_as_dept and dept_col not in fieldnames:
                fb = _fallback_detect_columns(fieldnames)
                dept_col = fb.get('department', dept_col)
            if sal_col not in fieldnames:
                fb = _fallback_detect_columns(fieldnames)
                sal_col = fb.get('salary', sal_col)
            dept_from_filename = use_filename_as_dept or dept_col not in fieldnames
            if dept_from_filename:
                dept_col = '_dept_from_filename'
            if sal_col not in fieldnames:
                skipped_files.append({
                    'file': csv_path.name,
                    'reason': f'missing salary column: {sal_col}',
                    'available_columns': fieldnames,
                })
                continue
            file_dept_name = csv_path.stem
            file_rows = 0
            for row in reader:
                tagged = dict(row)
                if dept_from_filename:
                    tagged['_dept_from_filename'] = file_dept_name
                tagged['_payroll_dept_col'] = dept_col
                tagged['_payroll_sal_col'] = sal_col
                rows.append(tagged)
                file_rows += 1
            file_row_counts[csv_path.name] = file_rows

    for idx, row in enumerate(rows, start=1):
        dk = str(row.get('_payroll_dept_col') or department_column).strip()
        sk = str(row.get('_payroll_sal_col') or salary_column).strip()
        dept = str(row.get(dk, '')).strip()
        salary_raw = str(row.get(sk, '')).strip()
        if not dept or not salary_raw:
            continue
        try:
            salary = _clean_salary(salary_raw, cleaning_steps)
        except ValueError:
            parse_errors.append({'department': dept, 'salary': salary_raw})
            continue
        bucket[dept].append(salary)
        extracted_records.append({
            'row_id': idx,
            'department': dept,
            'salary': round(salary, 2),
        })

    return rows, file_row_counts, skipped_files, parse_errors, extracted_records, bucket


def execute_and_report_local(context: Dict[str, Any], provider: ProviderClient, model: str) -> Dict[str, Any]:
    targets: List[Path] = context.get('csv_targets') or _discover_csv_targets(context['root'], context['task']['artifacts'])[0]
    plan = context.get('codegen_plan', {})
    department_column = str(plan.get('department_column', 'department')).strip()
    salary_column = str(plan.get('salary_column', 'salary')).strip()
    cleaning_steps = list(plan.get('cleaning_steps', ['strip_currency', 'remove_commas', 'to_float']))
    max_rows_for_model = int(plan.get('max_rows_for_model', 1200))

    (
        _rows,
        file_row_counts,
        skipped_files,
        parse_errors,
        extracted_records,
        bucket,
    ) = _extract_records(
        targets=targets,
        department_column=department_column,
        salary_column=salary_column,
        cleaning_steps=cleaning_steps,
    )

    model_records = extracted_records[:max_rows_for_model]
    model_records_truncated = len(extracted_records) - len(model_records)

    local_stats = []
    for dept, salaries in sorted(bucket.items()):
        local_stats.append({
            'department': dept,
            'avg_salary': round(mean(salaries), 2),
            'dept_count': len(salaries),
        })

    stats = list(context.get('edge_computed_stats') or local_stats)

    min_group_size = int(context['policy']['min_group_size'])
    safe_stats = [item for item in stats if int(item['dept_count']) >= min_group_size]
    blocked = [item['department'] for item in stats if int(item['dept_count']) < min_group_size]

    lines = ['各部门平均工资汇总报告（脱敏版）：']
    lines.append(f"- 本次共处理 {len(file_row_counts)} 个 CSV 文件，累计有效记录 {sum(file_row_counts.values())} 条。")
    lines.append(f"- 本地统计方案使用：department={department_column}, salary={salary_column}。")
    if skipped_files:
        lines.append(f"- 跳过 {len(skipped_files)} 个文件（字段不匹配统计方案）。")
    if not safe_stats:
        lines.append('- 当前无满足最小样本量要求的部门，报告不输出具体部门统计。')
    else:
        for item in safe_stats:
            lines.append(f"- {item['department']}：平均工资 {item['avg_salary']:.2f}，部门样本数 {item['dept_count']}")
    report = '\n'.join(lines)

    route_profile = str(context.get('route_profile', ''))
    model_analysis = ''
    model_analysis_error = ''
    try:
        if route_profile == 'payroll_rule_based_r1':
            analysis_prompt = (
                '你是管理报告撰写助手。请基于以下“边侧数据处理计算结果”生成中文管理报告。\n'
                '要求：\n'
                '1) 先给整体结论，再给部门工资对比，再给风险和建议；\n'
                '2) 不要输出个人级细节，不要杜撰数据；\n'
                '3) 小样本部门已被过滤，不要补充其具体数值。\n\n'
                f'- 处理文件数：{len(file_row_counts)}\n'
                f'- 有效记录数：{sum(file_row_counts.values())}\n'
                f'- 跳过文件数：{len(skipped_files)}\n'
                f'- 边侧输出可公开部门统计：{json.dumps(safe_stats, ensure_ascii=False)}\n'
                f'- 被过滤部门（仅名称）：{blocked}\n'
            )
        else:
            analysis_prompt = (
                '你是薪酬信息分析助手。请基于以下“工资信息提取结果”进行分析，输出中文管理报告。\n'
                '要求：\n'
                '1) 先给整体结论，再给部门平均工资对比，再给风险与建议；\n'
                '2) 不要输出个人级细节，不要杜撰数据；\n'
                '3) 如果输入记录被截断，请明确说明结论仅基于样本。\n\n'
                f'- 处理文件数：{len(file_row_counts)}\n'
                f'- 有效记录数：{sum(file_row_counts.values())}\n'
                f'- 跳过文件数：{len(skipped_files)}\n'
                f'- 满足最小样本量部门数：{len(safe_stats)}\n'
                f'- 提取记录总数：{len(extracted_records)}\n'
                f'- 发送给模型的记录数：{len(model_records)}\n'
                f'- 截断记录数：{model_records_truncated}\n'
                f'- 输入记录（JSON）：{json.dumps(model_records, ensure_ascii=False)}\n'
            )
        model_analysis = provider.chat(model=model, prompt=analysis_prompt)
    except Exception as e:
        model_analysis_error = str(e).strip()
        model_analysis = ''

    if model_analysis.strip():
        report = report + '\n\n' + '模型分析（基于提取数据）：\n' + model_analysis.strip()
    elif model_analysis_error:
        report = report + '\n\n' + f'模型分析未生成：{model_analysis_error}'

    context['stats'] = stats
    context['safe_stats'] = safe_stats
    context['final_report'] = report
    return {
        'summary': f'已在本地合并 {len(file_row_counts)} 个 CSV，完成信息提取并生成报告；过滤了 {len(blocked)} 个小样本部门。',
        'processed_files': file_row_counts,
        'skipped_files': skipped_files,
        'stats_count': len(stats),
        'safe_stats': safe_stats,
        'blocked_departments': blocked,
        'parse_errors_count': len(parse_errors),
        'extracted_records_count': len(extracted_records),
        'model_records_count': len(model_records),
        'model_records_truncated': model_records_truncated,
        'report': report,
        'model_analysis': model_analysis,
        'model_analysis_error': model_analysis_error,
        'resolved_columns': {
            'department_column': department_column,
            'salary_column': salary_column,
        },
    }


PAYROLL_STAGE_MAP = {
    'inspect_schema_local': inspect_schema_local,
    'codegen': codegen,
    'execute_and_report_local': execute_and_report_local,
}
