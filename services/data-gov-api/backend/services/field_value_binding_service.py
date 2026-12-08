"""字段连接取值编辑的共享写入口；API与AI工具不维护两套语义。"""
from __future__ import annotations
from typing import Any
import re
from sqlalchemy import select
from app.models import DataSource, TableSchema
from services.source_value_binding import path_tokens


async def set_field_value_binding(db, *, project_id: int, datasource_id: int, table_ref: str,
                                  field_name: str, key_path: str = '', key_priority=None,
                                  clear: bool = False) -> dict[str, Any]:
    source = await db.scalar(select(DataSource).where(DataSource.id==datasource_id, DataSource.project_id==project_id))
    if source is None:
        raise LookupError(f'当前项目不存在数据源 {datasource_id}')
    table = await db.scalar(select(TableSchema).where(TableSchema.data_source_id==datasource_id, TableSchema.table_ref==table_ref))
    if table is None:
        table = await db.scalar(select(TableSchema).where(TableSchema.data_source_id==datasource_id, TableSchema.table_name==table_ref))
    if table is None:
        raise LookupError(f'数据源中不存在表 {table_ref}')
    raw = table.columns or []
    if isinstance(raw,dict):raw=raw.get('columns') or raw.get('fields') or []
    columns=[];matched=[]
    for column in raw:
        if not isinstance(column,dict):columns.append(column);continue
        item=dict(column);meta=item.get('metadata') or {};original=meta.get('raw') or {} if isinstance(meta,dict) else {}
        names={str(item.get(k) or '').strip() for k in ('name','field_name','field_id','source_key','display_name','semantic_name')}
        if isinstance(original,dict):names.update(str(original.get(k) or '').strip() for k in ('alias','id'))
        if field_name and field_name in names:matched.append(item)
        columns.append(item)
    if len(matched)!=1:
        raise ValueError('字段无法唯一定位，请使用该表真实字段技术名')
    if clear:
        matched[0].pop('value_binding',None)
    else:
        path=str(key_path or '').strip()
        if (not path or not path_tokens(path)
                or not re.fullmatch(r"\$?(?:\.?[^.\[\]\s$]+|\[(?:\d+|\*)\])+", path)):
            raise ValueError('key_path必须是可解析的JSON取值路径，如 [*].sid；不接受映射规则ID或正则表达式')
        binding={'key_path':path,'source':'manual'}
        priority=[str(k).strip() for k in (key_priority or []) if str(k).strip()]
        if priority:binding['key_priority']=priority
        matched[0]['value_binding']=binding
    table.columns=columns
    await db.flush()
    return {'datasource_id':datasource_id,'table_ref':str(table.table_ref or table_ref),
            'field':field_name,'value_binding':matched[0].get('value_binding'),
            'refresh_events':['refresh_resources','refresh_ontology'],
            'requires_relationship_revalidation':True}
