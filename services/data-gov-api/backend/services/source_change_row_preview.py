"""Display facts for a data change batch, separate from row storage state."""


def event_preview(kind, before, after):
    operation = {'insert': 'insert', 'update': 'update', 'delete': 'delete', 'restore': 'insert'}.get(kind, 'unknown')
    return {
        'operation': operation,
        'before_data': before if operation != 'insert' and isinstance(before, dict) else None,
        'after_data': after if operation != 'delete' and isinstance(after, dict) else None,
    }


def snapshot_preview(origin, row_state, data):
    if row_state == 'deleted':
        return event_preview('delete', data, None)
    return {
        'operation': 'write' if origin == 'sql_dataset' else 'unknown',
        'before_data': None,
        'after_data': data,
    }


def preview_columns(items):
    return list(dict.fromkeys(
        key for item in items for side in ('before_data', 'after_data') for key in (item.get(side) or {})
    ))
