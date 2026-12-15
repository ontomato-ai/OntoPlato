"""Runtime provider package.

API providers are project-scoped definitions compiled by ``http_api``. This
package intentionally exports no vendor implementation, so importing the
generic provider cannot make a vendor appear in the platform catalog.
"""

__all__: list[str] = []
