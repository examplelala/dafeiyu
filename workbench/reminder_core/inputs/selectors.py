"""Pure, declarative predicates over structured records."""
import json


def matches_fields(fields,filters,missing):
    if isinstance(fields.get('fields'),dict): fields=fields['fields']
    def text(value):
        if isinstance(value,list): return ''.join(text(v) for v in value)
        if isinstance(value,dict): return str(value.get('text') or value.get('name') or json.dumps(value,ensure_ascii=False))
        return str(value) if value is not None else ''
    for condition in filters:
        field=condition['field']
        if field not in fields:
            missing.add(field);return False
        value=text(fields[field]);expected=condition['value']
        if condition['op']=='eq' and value!=expected: return False
        if condition['op']=='ne' and value==expected: return False
        if condition['op']=='in' and value not in expected: return False
    return True

