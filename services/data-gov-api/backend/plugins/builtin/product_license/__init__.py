"""Product license plugin."""

from plugins.base import BackendPlugin, load_plugin_manifest

from .routes import router


class Plugin(BackendPlugin):
    manifest = load_plugin_manifest(__package__)

    def register(self, context):
        context.register_router(router)
