# Model and data

Read this page to map business objects, connect an ontology to an existing data source, or check which structures an Agent can actually query.

## Review the target domain's existing ontology before making changes

Sign in with a domain account that has permission to manage models and data sources, then open **Ontology manager → Facts → Ontology graph** in the target domain. First learn which classes, attributes, and relationships already exist, so you do not create duplicate classes or break existing mappings.

When modeling and connecting data, align these five things:

| What to confirm or create | Facts to establish |
| --- | --- |
| Object type (class) | Which business entity each instance represents, and which primary key field uniquely identifies it |
| Attribute | The data type and actual business meaning of each field |
| Relationship | Which two object types it connects, the direction, and the join field it uses |
| Data source and mapping | Where the raw data lives, and which tables and fields in the physical database correspond to each class, attribute, and relationship |
| Ontomap | A data-source-oriented description of the ontology and mappings, used to import or synchronize models in bulk |

<a name="connect-and-verify"></a>

## Connect a data source, import, and verify

1. **Check or configure the data source connection**: open **System settings → Connections → Data adapters** to review existing data sources or test connectivity.
2. **Connect and model**: to create a data source connection, import an ontology, or adjust physical mappings, find the matching procedure in this repository's [`ontoplato-model-builder` skill](../../../skills/en/ontoplato-model-builder/SKILL.md).
3. **Verify the model and the data path**: after the import, check class, attribute, and relationship definitions under **Ontology manager → Facts**, then spot-check sample records in the **Object browser**. To confirm that an Agent can also read the data, run the [Quickstart](../quickstart.md) with the target identity.

## Troubleshoot and extend

- **Fields or relationships not found**: check the model definitions and field mappings in the Ontology manager first, then use [Identity and access](identity-and-access.md) to check whether the current account has read access to the corresponding classes and fields.
- **A data source type the platform does not support yet**: read [Data adapter plugins](data-adapter-plugins.md) for the plugin directory layout, SPI discovery, and API version contract, then use this repository's [`ontoplato-adapter-builder` skill](../../../skills/en/ontoplato-adapter-builder/SKILL.md) to develop a standalone data adapter plugin.
- **Customize how individual ontology objects render**: see [Configurable Object Views](object-views.md).
