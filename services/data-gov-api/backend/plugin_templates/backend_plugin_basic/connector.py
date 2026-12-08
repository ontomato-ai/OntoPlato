"""Optional datasource connector implementation notes.

For a connector plugin, subclass ``services.connectors.base.BaseConnector``
and implement connect/fetch_schemas/fetch_schema/preview_data/execute_query/
close.  Register it through ``ConnectorExtension`` in Plugin.register().

Do not copy credentials into data-sync-service.  A connector declared with
``database_like=True`` and ``sync_supported=True`` is streamed through the
main backend's governed internal source-row API.
"""
