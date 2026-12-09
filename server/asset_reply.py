"""Validate each requested asset independently; retain good siblings of bad rows."""
from __future__ import annotations

import json
from pydantic import ValidationError

FIELDS = ('description', 'visualAnchor', 'continuityNotes')
LABELS = {'description': '资产说明', 'visualAnchor': '视觉特征', 'continuityNotes': '连续性约束'}


def readable_text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [readable_text(item) for item in value]
        if not all(isinstance(part, str) for part in parts):
            return value
        return '\n'.join(part for part in parts if part)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return value


def parse_asset_drafts(data, items, result_type):
    requested = {item.id: item for item in items}
    rows = data.get('assets') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return [], {aid: '回复缺少资产列表' for aid in requested}
    candidates = {}
    duplicates = set()
    issues = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        aid = str(row.get('id') or '').strip()
        # Missing ID may be recovered only from an exact, unique requested name.
        # An explicitly wrong ID is never reassigned to another/project asset.
        if not aid:
            matches = [a.id for a in items if row.get('name') == a.name
                       and row.get('kind', a.kind) == a.kind]
            aid = matches[0] if len(matches) == 1 else ''
        if aid not in requested:
            continue
        if aid in candidates:
            duplicates.add(aid)
        candidates[aid] = row
    accepted = []
    for aid, original in requested.items():
        row = candidates.get(aid)
        if aid in duplicates:
            issues[aid] = '同一资产重复返回'; continue
        if row is None:
            issues[aid] = '未返回该资产'; continue
        if row.get('kind', original.kind) != original.kind or row.get('name', original.name) != original.name:
            issues[aid] = '名称或类型与当前资产不一致'; continue
        candidate = dict(id=aid, kind=original.kind, name=original.name,
            **{field: readable_text(row.get(field, getattr(original, field))) for field in FIELDS})
        try:
            accepted.append(result_type.model_validate({'assets': [candidate]}).assets[0])
        except ValidationError as error:
            problems = []
            for issue in error.errors(include_input=False, include_context=True, include_url=False)[:3]:
                field = str(issue['loc'][-1]); label = LABELS.get(field, '资产字段')
                limit = issue.get('ctx', {}).get('min_length')
                problems.append(f'{label}不足{limit}字符' if limit else f'{label}格式不完整')
            issues[aid] = '；'.join(problems)
    return accepted, issues
