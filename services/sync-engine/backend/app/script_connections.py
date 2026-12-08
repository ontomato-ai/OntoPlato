"""插件到语言运行时的连接描述，不允许 DAG worker 猜测新插件协议。"""
from __future__ import annotations

from .targets.registry import _load_symbol


def connection_descriptor(plugin, target: dict, language: str) -> dict:
    if not plugin or not plugin.enabled:
        raise ValueError('脚本引用的目标插件不可用')
    adapter = (plugin.manifest.get('language_adapters') or {}).get(language)
    if adapter:
        factory = adapter.get('connection_factory') if isinstance(adapter,dict) else None
        if not factory: raise ValueError('语言适配缺少 connection_factory')
        result = _load_symbol(factory)(target)
        if not isinstance(result,dict) or not isinstance(result.get('config'),dict):
            raise ValueError('插件连接适配返回无效描述')
    else:
        if plugin.target_type == 'postgresql':
            from .targets.plugins.postgresql.driver import postgresql_connection_params
            params = postgresql_connection_params(target)
        elif plugin.target_type == 'mysql':
            from .targets.plugins.mysql.driver import mysql_connection_params
            params = mysql_connection_params(target)
        else:
            raise ValueError(f'{plugin.target_type} 尚未提供 {language} 连接适配，请先验证插件适配')
        result={'target_type':plugin.target_type,'endpoint':target.get('endpoint'),
            'config':{**(target.get('config') or {}),'host':params.get('host'),'port':params.get('port'),
                      'database':params.get('dbname') or params.get('database')},
            'auth_config':{'username':params.get('user'),'password':params.get('password')}}
    return {**result,'contract':'data-sync-connection/v1','plugin_id':plugin.manifest['name'],
        'plugin_version':plugin.manifest['version'],'connection_id':target['id'],'role':'target',
        'capabilities':plugin.manifest.get('capabilities',{})}
