# Model and data

Read this page to map business objects, connect an ontology to an existing data source, or check which structures an Agent can actually query.

## Review the target domain's existing ontology before making changes

Ontology manager catalogs align their search fields, control heights, and list spacing so switching pages keeps the layout stable. The Actions catalog shows its total once, in the list footer.

Sign in with a domain account that has permission to manage models and data sources, then open **Ontology manager → Facts → Ontology graph** in the target domain. First inspect which classes, attributes, and relationships already exist so you do not create duplicate classes or break existing mappings.

Ontology graph, Object types, Attributes, Relation types, and Visual modeling support **Model layer**:

- **Business model**: the default view shows business objects such as people, organizations, and equipment, with their relationships.
- **Knowledge model**: shows Episteme's built-in knowledge types, including documents, versions, passages, mentions, and assertions.

Ontology graph places its model switch at the top of the canvas. Visual modeling uses a model dropdown in the page header, leaving the canvas editing toolbar unobstructed.

Opening the graph or switching model layers fits and centers every node, including isolated nodes; dragging a node preserves the current view. Graph nodes, relationships, path choices, and header counts change together with the layer; other catalogs filter their rows and choices to the selected layer. Existing object-detail links select the layer published by the target record. Layers organize browsing without moving data or granting additional permissions. New business classes, including business classes created through knowledge processing, remain in the business model even if their storage belongs to the knowledge base. The selected page layer does not restrict Agent retrieval: Agents can still combine business data and knowledge within their existing permissions and knowledge scope.

When modeling and connecting data, align these five things:

| What to confirm or create | Facts to establish |
| --- | --- |
| Object type (class) | Which business entity each instance represents, and which primary key field uniquely identifies it |
| Attribute | The data type and actual business meaning of each field |
| Relationship | Which two object types it connects, the direction, and the join field it uses |
| Data source and mapping | Where the raw data lives, and which tables and fields in the physical database correspond to each class, attribute, and relationship |
| Ontomap | A data-source-oriented description of the ontology and mappings, used to import or synchronize models in bulk |

Keep the following boundaries in mind when modeling:

- **Primary key constraints**: every object type must have exactly one enabled `varchar` primary key attribute, and its name must match an actual underlying field (M3 single-item modeling and primary key switching additionally require the primary key to be `id`). If any existing object type in the model has an invalid primary key, saving a single model edit is rejected until the non-compliant class is fixed.
- **Metadata by default, physical changes only when explicit**: ordinary ontology saves modify only the model definition. To create tables, add columns, or create `n:n` bridge tables, trigger **Materialize physical table** on the object type detail page or call the ontology service's explicit materialization endpoint from internal ingestion. Adapter capability and database-account permission still decide whether the operation can run.
- **Materialization is additive**: routine materialization creates missing class tables, nullable attribute columns, and `n:n` bridge tables; it never drops unknown tables/columns or changes existing column types. Deleting a class or attribute remains metadata-only and preserves physical history. Technical renames and column type changes use a separate explicit migration operation; a failed database conversion reports an error and leaves the old column and data intact.
- **Product references** block deletion of actions, metric views, functions, and object types. They also block taking actions and metric views offline. The delete confirmation lists the affected panels and projections you can view and counts any hidden references. Clear the references in the affected panels or projections, or remove the binding in **Object Detail Configuration**, before retrying.
- **Cascading delete protection**: deleting an object type also deletes any relationship whose endpoints include that class; attributes currently used as join fields by a relationship cannot be deleted.

<a name="model-interfaces"></a>

## Model Interfaces

When one business contract applies to multiple concrete object types, maintain an Interface under **Ontology manager → Facts → Interfaces**. Interfaces and object types share one ontomap, but an Interface is a virtual contract: it stores no data, cannot be instantiated directly, and creates no table in the underlying data source. A concrete class implements an Interface by declaring attribute mappings, source-local relationship mappings, and optional action mappings.

- Define Interface attributes, relationships, and action contracts under its Interface name, then map each item in an implementing class to a concrete attribute, relationship, or write Action. Saving either side does not overwrite the other kind of definition.
- All implementations of one Interface must use the same data source (adapter source). Interface inheritance, cross-source implementations, cross-source Interface relationships, and attribute-expression mappings are not supported. Relationship contracts support `outgoing` and `incoming` directions and evaluate queries using each concrete implementation's permissions.
- DSL and MetricViews can query one or more implementing classes directly through the Interface name; results include concrete implementation identity, while row and field permissions are still trimmed for each concrete class. Elasticsearch/OpenSearch and M3 do not support Interface reads.
- Interface action contracts dispatch through `callInterface` by Interface name, action name, and implementing class name. The inner Action independently enforces permissions, publication state, preconditions, write scope, and audit. There is no shared transaction or platform-wide idempotency key across Actions, so callers must provide retry idempotency where needed.

In the public `ontoplato-plugins` repository, `release/5.0` and `develop` provide Interface reads for DM, DB2, and Oracle; `release/4.x` preserves the previous adapters without Interface support. After upgrading to a platform release with Interfaces, install the plugin version that matches the current platform branch when using these external adapters.

<a name="connect-and-verify"></a>

## Connect a data source, import, and verify

1. **Check or configure the data source connection**: open **System settings → Connections → Data adapters** to review existing data sources, configure connection fields, or test connectivity with the current draft (testing neither saves nor switches the active configuration).
   - **Built-in adapters**: PostgreSQL, MySQL, SQL Server, GaussDB, ClickHouse, DuckDB, MongoDB, ArangoDB, Neo4j, Elasticsearch, OpenSearch, M3, and TDengine.
   - **Multi-data-source mode**: a single domain can configure multiple data sources and route each object type to a specific data source. Note: M3 cannot be one of multiple data sources; a relationship can be read or written only when both endpoint object types route to the same data source; tables with the same name from two data sources cannot both become ontology classes.
2. **Connect and model**: to create a data source connection, import an ontology, or adjust physical mappings, follow `skills/en/ontoplato-model-builder/SKILL.md` in this repository. Inside a platform-hosted session, the skill maintains ontology definitions, explicitly materializes/migrates supported physical structures through the ontology service, and writes through data ingestion or published Actions without connecting directly to the business database; unsupported automated materialization falls back to proposals and SQL for operators.
   When an internal sync engine moves to the ontology service's explicit materialization and batch-write endpoints, see the [Data ingestion and explicit materialization API](data-ingestion-api.md) for request and receipt contracts.
3. **Verify the model and the data path**: after the import, check class, attribute, and relationship definitions under **Ontology manager → Facts**, then spot-check sample records in **Object browser** (`/browser/data`) using table mode (with pagination, multi-condition filtering, sorting, and current-page CSV export) and instance graph mode (proportional overview sampled by instance count, with search and step-by-step neighborhood expansion). To confirm that an Agent can also read the data, run [Quickstart](../quickstart.md) with the target identity.
4. **Vector resource attachments**: files or text can be attached to object instances as vector attributes for similarity search, and viewed or downloaded by file entry on the object detail page.

Object browser supports **Business objects**, **Knowledge objects**, and **All** scopes. It starts with business objects and remembers your last choice. In instance graph mode, switch scope at the top of the canvas; in table mode, use the dropdown before the object type selector. Scope filters object types, search, overview samples, and statistics together. Existing links to a knowledge object type select the knowledge scope. Neighborhood expansion can still follow relationships across model layers within your permissions.

## Troubleshoot and extend

- **Fields or relationships not found, or Object browser shows "Read failed"**: first distinguish a **read failure** from a **permission boundary**—Object browser explicitly marks per-class errors such as missing tables, missing columns, or unconfigured multi-source routing as "Read failed" with the reason (excluding them from the total instance count rather than showing `0`). If the call succeeds but classes, fields, or records are missing, check the model definitions and field mappings in Ontology manager first, then use [Identity and access](identity-and-access.md) to check the current account's data permissions.
- **A data source type the platform does not support yet**: read [Data adapter plugins](data-adapter-plugins.md) for the plugin directory layout, SPI discovery, and API version contract, then use `skills/en/ontoplato-adapter-builder/SKILL.md` in this repository to develop a standalone data adapter plugin.
- **Customize layouts and views for individual ontology objects**: see [Configurable Object Views](object-views.md).
