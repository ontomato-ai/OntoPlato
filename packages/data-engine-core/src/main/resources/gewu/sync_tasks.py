# ontomato-python:2
import json
from query_runtime import parameters


def count(key):
    value = parameters[key]
    if type(value) not in (int, float) or not 0 <= value <= 9007199254740991 or int(value) != value:
        raise ValueError('同步任务计数必须是非负整数')
    return int(value)


# Same scope as SyncRunsV2: full project summary, not the current page.
# API dispatches may already reference a standard batch and are not added.
print(json.dumps({'answer': [{
    'active': count('active_count') + count('execution_active_count'),
    'failed': count('failed_count') + count('execution_failed_count'),
}]}))
