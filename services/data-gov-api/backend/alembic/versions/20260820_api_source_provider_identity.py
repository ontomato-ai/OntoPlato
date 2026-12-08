"""Separate the generic HTTP connector from provider identities."""

from alembic import op
import sqlalchemy as sa


revision = "20260820_api_source_provider_identity"
down_revision = "20260819_merge_release_validation_and_semantic_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "api_source_resource_bindings",
        sa.Column("provider_key", sa.String(100), nullable=True),
    )
    op.add_column(
        "api_source_resource_bindings",
        sa.Column("provider_version", sa.String(50), nullable=True),
    )

    # Known legacy provider connectors can be mapped without consulting the
    # datasource row.  Do this before normalizing the connector identity so
    # the old provider key is not lost.
    op.execute(
        """
        UPDATE api_source_resource_bindings
        SET connector_key = 'http_api',
            connector_version = '1.0.0',
            provider_key = 'mingdao_hap_v3',
            provider_version = COALESCE(provider_version, '1.0.0')
        WHERE provider_key IS NULL
          AND lower(connector_key) = 'mingdao_hap_v3'
        """
    )

    # ``api_source`` was an early generic connector alias.  It has no vendor
    # identity, so migrate it to the generic REST Provider explicitly.
    op.execute(
        """
        UPDATE api_source_resource_bindings
        SET connector_key = 'http_api',
            connector_version = '1.0.0',
            provider_key = 'generic_rest',
            provider_version = COALESCE(provider_version, '1.0.0')
        WHERE provider_key IS NULL
          AND lower(connector_key) = 'api_source'
        """
    )

    # Older generic API bindings had only connector_key=http_api.  Derive the
    # provider from the owning datasource configuration when it is present;
    # leave unknown records nullable so they can be repaired from the source
    # definition instead of persisting the invalid provider key ``http_api``.
    # The predicate is semantically ``lower(connector_key) = 'http_api'``;
    # qualify it in SQL because the UPDATE target has an explicit alias.
    op.execute(
        """
        UPDATE api_source_resource_bindings AS binding
        SET provider_key = lower(COALESCE(
                NULLIF(source.config->>'provider_key', ''),
                NULLIF(source.config #>> '{provider_config,provider_key}', '')
            )),
            provider_version = COALESCE(
                NULLIF(source.config->>'provider_version', ''),
                NULLIF(source.config #>> '{provider_config,provider_version}', ''),
                '1.0.0'
            )
        FROM data_sources AS source
        WHERE binding.datasource_id = source.id
          AND binding.provider_key IS NULL
          AND lower(binding.connector_key) = 'http_api'
          AND COALESCE(
                NULLIF(source.config->>'provider_key', ''),
                NULLIF(source.config #>> '{provider_config,provider_key}', '')
              ) IS NOT NULL
        """
    )

    # DataSource.type is the user-facing connector category.  Move legacy
    # Mingdao rows to the generic category and retain the provider in config;
    # the identity normalizer can still read legacy top-level provider fields.
    op.execute(
        """
        UPDATE data_sources
        SET type = 'http_api',
            config = jsonb_set(
                jsonb_set(
                    COALESCE(config::jsonb, '{}'::jsonb),
                    '{provider_key}',
                    CASE
                        WHEN lower(type) = 'mingdao_hap_v3'
                            THEN '"mingdao_hap_v3"'::jsonb
                        ELSE '"generic_rest"'::jsonb
                    END
                ),
                '{provider_version}', '"1.0.0"'::jsonb
            )::json
        WHERE lower(type) IN ('mingdao_hap_v3', 'api_source')
        """
    )


def downgrade() -> None:
    # Downgrade only removes the added columns.  Reversing datasource/provider
    # values would be lossy for records created after this migration.
    op.drop_column("api_source_resource_bindings", "provider_version")
    op.drop_column("api_source_resource_bindings", "provider_key")
