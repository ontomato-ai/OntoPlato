"""脚本输入输出与运行环境契约。仅接受已实现的 schema 子集，不能静默忽略约束。"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import shutil
import subprocess
import os
import math


def validate_schema(schema):
    if not isinstance(schema, dict):
        raise ValueError('输入输出 schema 必须为对象')
    allowed = {'type','properties','required','items','enum','additionalProperties','description','title'}
    if set(schema) - allowed:
        raise ValueError('暂不支持的 schema 约束：' + ', '.join(sorted(set(schema)-allowed)))
    if schema.get('type') not in {None,'object','array','string','number','integer','boolean','null'}:
        raise ValueError('schema type 无效')
    if not isinstance(schema.get('properties',{}),dict) or not isinstance(schema.get('required',[]),list):
        raise ValueError('schema properties/required 无效')
    if any(not isinstance(k,str) for k in schema.get('required',[])):
        raise ValueError('schema required 必须为字段名列表')
    if type(schema.get('additionalProperties',True)) is not bool:
        raise ValueError('additionalProperties 仅支持布尔值')
    if 'enum' in schema and (not isinstance(schema['enum'],list) or not schema['enum']):
        raise ValueError('enum 必须是非空列表')
    for child in schema.get('properties',{}).values(): validate_schema(child)
    if 'items' in schema: validate_schema(schema['items'])
    return schema


def validate_value(value, schema, path='$'):
    validate_schema(schema)
    kind = schema.get('type')
    valid = {'object':isinstance(value,dict),'array':isinstance(value,list),
        'string':isinstance(value,str),'number':type(value) in (int,float),
        'integer':type(value) is int,'boolean':type(value) is bool,'null':value is None}
    if kind and not valid[kind]: raise ValueError(f'{path} 不符合 {kind} 类型契约')
    if type(value) is float and not math.isfinite(value):raise ValueError(f'{path} 不允许非有限数值')
    if 'enum' in schema and value not in schema['enum']: raise ValueError(f'{path} 不在允许值中')
    if isinstance(value,dict):
        missing=set(schema.get('required',[]))-value.keys()
        if missing: raise ValueError(f'{path} 缺少字段：' + ', '.join(sorted(missing)))
        properties=schema.get('properties',{})
        if schema.get('additionalProperties') is False and value.keys()-properties.keys():
            raise ValueError(f'{path} 包含未声明字段')
        for key,child in properties.items():
            if key in value: validate_value(value[key],child,path+'.'+key)
    if isinstance(value,list) and 'items' in schema:
        for index,item in enumerate(value): validate_value(item,schema['items'],f'{path}[{index}]')


@lru_cache(maxsize=3)
def runtime_contract(language):
    """把真实解释器和离线驱动绑定到版本，升级依赖后必须重新验证脚本。"""
    executable={'python':None,'java':'java','javascript':'node'}[language]
    version=platform.python_version()
    if executable:
        if not shutil.which(executable): raise ValueError(f'缺少 {executable} 运行环境')
        version=subprocess.check_output([executable,'-version' if executable=='java' else '--version'],
            stderr=subprocess.STDOUT,timeout=10,text=True).strip()
    dependencies={}
    if language=='python':
        for name in ('SQLAlchemy','psycopg','PyMySQL','dmPython'):
            try: dependencies[name]=importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError: pass
    else:
        root=Path(os.getenv('SCRIPT_JAVA_DEPENDENCIES','/opt/datagov/script-dependencies/java') if language=='java'
            else os.getenv('SCRIPT_NODE_MODULES','/opt/datagov/script-dependencies/node_modules'))
        paths=sorted(root.glob('*.jar')) if language=='java' else sorted(p for p in root.rglob('*') if p.is_file())
        for file in paths:
            dependencies[str(file.relative_to(root))]=hashlib.sha256(file.read_bytes()).hexdigest()
    body={'language':language,'version':version,'dependencies':dependencies}
    body['fingerprint']=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    return body
