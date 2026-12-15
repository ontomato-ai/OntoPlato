"""DM database datasource plugin."""

from plugins.base import BackendPlugin, ConnectorExtension, load_plugin_manifest

from .connector import DMConnector, get_dm_driver_status


class Plugin(BackendPlugin):
    manifest = load_plugin_manifest(__package__)

    def register(self, context):
        context.register_connector(
            ConnectorExtension(
                type="dm",
                label="DM",
                category="database",
                connector_class=DMConnector,
                capabilities=["schema", "preview", "test", "source_analysis", "knowledge_extraction", "writeback"],
                sync_supported=True,
                database_like=True,
                form_schema={
                    "layout": "grid",
                    "fields": [
                        {
                            "key": "host",
                            "label": "主机地址",
                            "component": "input",
                            "required": True,
                            "placeholder": "例如 192.0.2.10",
                        },
                        {
                            "key": "port",
                            "label": "端口",
                            "component": "number",
                            "required": True,
                            "default": 5236,
                        },
                        {
                            "key": "schema",
                            "label": "模式名",
                            "component": "input",
                            "required": False,
                            "placeholder": "默认使用用户名",
                        },
                        {
                            "key": "username",
                            "label": "用户名",
                            "component": "input",
                            "required": True,
                        },
                        {
                            "key": "password",
                            "label": "密码",
                            "component": "password",
                            "required": True,
                            "secret": True,
                            "write_only": True,
                        },
                        {
                            "key": "dmsvc_path",
                            "label": "dm_svc.conf 路径",
                            "component": "input",
                            "required": False,
                            "placeholder": "安全连接时填写后端容器内路径",
                        },
                    ],
                },
                metadata={
                    "driver": "dmPython",
                    "driver_status": get_dm_driver_status(),
                    "default_port": 5236,
                },
            )
        )
