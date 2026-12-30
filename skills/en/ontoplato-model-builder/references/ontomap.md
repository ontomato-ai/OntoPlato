# ontomap specification

`get-ontomap` calls `GET /api/data-query/admin/getSchema`; `set-ontomap` calls `POST /api/data-query/admin/setSchema` with the complete ontomap object, **replacing** the domain's ontomap wholesale (no merge).

> **Read-back**: `get-ontomap` returns the server-normalized representation. Relationship fields actually present in storage, including `type`, `linkTable`, `linkTableFromField`, and `linkTableToField`, are returned unchanged; class entries may include server fields such as `classToCard: null` and `instanceToCard: null`. Verify semantic and structural equivalence rather than byte-for-byte JSON string equality, and preserve the returned relationship fields when editing.

| Field | Convention and semantics |
| --- | --- |
| `datasetDesc` | Business description of the entire dataset, injected into programming and question-splitting prompts. Write in the model's response language with business meanings, units, and enumerations. |
| `classList` | List of concrete class names in this domain; keep aligned with `name` entries in `classDefs`. It does not list Interfaces. |
| `interfaceList` | List of Interface names in this domain, normalized by the server from `interfaceDefs`; do not treat it as a separate authoring source. |
| `interfaceDefs` | Interface contract array with `name`, `showName`, `desc`, `attrs`, `relationships`, and optional `actionDefs`. Interfaces share the ontomap JSON with `classDefs` but are distinct types: not physical tables and not Definitions. |
| `interfaceImplementations` | Concrete-class implementation mappings with `interface`, `className`, `attributes`, `relationships`, and `actions`. Classes implement Interfaces here rather than adding an Interface name to `classDefs`. |
| class `name` | SQL table name or Elasticsearch/OpenSearch index name. Matched as an exact string internally; an extra leading `/` is tolerated only when the stored name itself has no `/`. Relational adapters interpolate it verbatim and unquoted into `FROM`/`JOIN` without schema prefix or case folding (put schema in the JDBC URL, e.g., PostgreSQL `currentSchema`). Elasticsearch/OpenSearch derives the physical index by trimming whitespace, lowercasing, replacing every character outside `/` and `a-z0-9_-` with `_`, and prepending `i` if the result starts with `-`, `_`, `+`, or `.`; only existing indices matching that derived name are reachable. |
| class `showName` | Display name used in UI and question-splitting subgraphs; not a SQL table name and not a substitute for class `desc`. |
| class `desc` | Class description shown in prompts; explain meaning, units, and scope in business language. |
| attr `name` | SQL column name or search document field name. Relational adapters interpolate `alias.column` verbatim and unquoted with the same matching rules as class `name`. |
| attr `showName` | Display name saved and returned with the ontomap; schema prompts and SQL use `name` and `desc`. |
| attr `desc` | Field description read by models; document meaning, units, and enumerations in business language. |
| attr `options` | Declared display options for `varchar`/`text` or numeric attributes: `[{"value": …, "label": …, "tone": …}]`. `value` is required, unique within the attribute, and typed to match the attribute; `label` overrides displayed text; `tone` is one of `default`, `info`, `success`, `warning`, `danger`. Presentation only—stored values outside the list are displayed and saved unchanged. Omit when unused. |
| `type` | One of `varchar`, `text`, `int`, `long`, `double`, `date`, `timestamp`, `vector`, matching the underlying mapping. `vector` stores a JSON array of resource references (`path`, `text`, optional `name`) and is not compared by equality/range. |
| `bizzKey` | Display field (business key) of the class: when defining a class via `set-ontomap` (or the attribute's Business key toggle in the ontology UI), set `true` on an attribute that lets people recognize the object (such as name, title, or document number; ask the user if unsure). Without one configured, objects display their primary key in the UI. When `true`, DSL queries also include this column automatically if omitted (the data retriever's SQL generator ignores this flag); set `false` on other attributes. |
| `enable` | Only `true` attributes appear in schema prompts and SQL (`false` hides them). Defaults to enabled; write `true` explicitly. |
| `primaryKey` | **Exactly one** `true` per class, and it must have `enable: true` and `type: "varchar"` or saving fails. Declaring the type does not convert underlying data; if the source key is non-string, prepare a compatible mapping (such as a view or string key column) via authorized data tools first. |
| relationship key | Stable identifier (`letters`, `digits`, `_`) written as `fromClass_verb_toClass` (e.g., `emp_belongs_to_dept`), not a bare class-pair join (`emp_dept`). Models copy it into DSL; actual meaning lives in `desc`. |
| relationship `type` | One of `fk`, `n:n`, or `graph`. When omitted, inferred for legacy compatibility (`linkTable` → `n:n`, `fromField`/`toField` → `fk`, otherwise → `graph`). Declare `type` explicitly on new relationships. |
| `fromClass`, `toClass` | Endpoint class `name` values. Direction runs from `fromClass` to `toClass` and carries semantic meaning. |
| `fromField` | Existing join column on `fromClass`: foreign key for `fk`, or `fromClass` primary key (usually `id`) for `n:n`. Required when `list-datasources` reports `requiresJoinFields: true`. |
| `toField` | Existing join column on `toClass`: join condition is `fromClass.fromField = toClass.toField` for `fk`, or `toClass` primary key (usually `id`) for `n:n`. Graph sources with `requiresJoinFields: false` use native edges. |
| `linkTable` | `n:n` only: physical bridge table name, interpolated verbatim like class `name`. `set-ontomap` saves semantics only; call explicit `materialize` with this relationship when its table is needed. |
| `linkTableFromField` | `n:n` only: bridge-table column storing `fromClass` primary keys. |
| `linkTableToField` | `n:n` only: bridge-table column storing `toClass` primary keys; must differ from `linkTableFromField`. |
| relationship `desc` | Relationship description; must be a **predicate** (verb phrase) reading cleanly from `fromClass` to `toClass`—see rules below. |

### Interface definitions and mappings

`classList` / `classDefs` still describe concrete classes and their physical mappings only. Interfaces use separate structures in the same ontomap. The UI maintains Classes and Interfaces in two places, while `get-ontomap` / `set-ontomap` read and write the same `json_rule`.

- An Interface name is unique across concrete classes and other Interfaces in the domain. Use a readable, stable business name rather than a random UUID.
- An Interface is a shared contract. It cannot be instantiated as a physical object, cannot inherit from another Interface, and defines no `methods`, read methods, or write methods.
- All implementations of one Interface must belong to one adapter source. Interface relationships and the concrete relationships mapped for them cannot cross adapter sources.
- An Interface declares at least one attribute, each with `name`, `type`, `required`, and optional `showName` / `attrDesc`. The `__ontomato_` prefix is reserved for platform identity fields and cannot be used as an Interface attribute name.
- Each Interface relationship is `{name, target: {kind: "class" | "interface", name}, direction: "outgoing" | "incoming", cardinality: "one" | "many", required, description}`. `direction` defaults to `outgoing`: `outgoing` makes the current Interface the source and `target` the counterpart endpoint; `incoming` makes the counterpart the source and the current Interface the target. `target` always names the counterpart type. `target.kind: "interface"` models an association to another Interface, not Interface inheritance.
- `interfaceImplementations[].attributes` maps each Interface attribute name to an enabled attribute on the concrete class. Types must match and every required attribute must be mapped.
- `interfaceImplementations[].relationships` maps an Interface relationship name to `{relation: concreteRelationshipName, targetClass: counterpartConcreteClassName}`. `targetClass` is always the concrete class implementing the counterpart type; when the contract target is an Interface, `targetClass` must implement that Interface. With `direction: "outgoing"`, the concrete relationship must have `fromclass = implementingClass` and `toclass = targetClass`; with `direction: "incoming"`, it must have `fromclass = targetClass` and `toclass = implementingClass`.
- Incoming example: Interface `AlertRecord` is implemented by `alert`, declares `belongs_to_airport` targeting class `airport` with `direction: "incoming"`, and maps it as `{relation: "airport_has_alert", targetClass: "airport"}`; the concrete relationship is `airport -> alert`.
- `actionDefs` declares Action contracts as `{name, showName, required, description, parameters: [{name, type, description}]}`. `parameters` is non-empty and its first entry must be exactly `{"name":"objectKey","type":"TYPE_STRING"}`; `objectKey` may be null. Action contracts do not support `TYPE_FILE` parameters.
- `interfaceImplementations[].actions` maps each Interface `actionDef` name to a concrete Action ID, not inline code. The mapped Action must be in the same domain, be a write Action, use automatic approval mode, declare no `TYPE_FILE` parameter, and match the contract's parameter names, types, and order exactly. Every required Action must be mapped for each implementation.
- `contractHash` is a read-only contract digest computed by the service and returned on readback; do not maintain it as a hand-authored business field.

Among the built-in adapters, Interface reads are enabled for PostgreSQL, MySQL, SQL Server, ClickHouse, GaussDB, DuckDB, MongoDB, Neo4j, ArangoDB, and TDengine. M3, Elasticsearch, and OpenSearch are not supported and reject implementation mappings or data-source switches that depend on Interface reads. Other adapters follow their data-source capability flag.

Interface definition and implementation example (append to the same ontomap; replace `<actionId>` with a saved concrete Action ID in the current domain):

```json
{
  "interfaceDefs": [
    {
      "name": "Facility",
      "showName": "Facility",
      "desc": "Shared facility contract for airports and plants",
      "attrs": [
        {
          "name": "code",
          "showName": "Facility code",
          "type": "varchar",
          "required": true,
          "attrDesc": "Business code of the facility"
        },
        {
          "name": "name",
          "showName": "Facility name",
          "type": "varchar",
          "required": true,
          "attrDesc": "Display name of the facility"
        }
      ],
      "relationships": [
        {
          "name": "facility_has_alert",
          "target": {"kind": "class", "name": "alert"},
          "direction": "outgoing",
          "cardinality": "many",
          "required": true,
          "description": "has alerts"
        }
      ],
      "actionDefs": [
        {
          "name": "ensureAlert",
          "showName": "Ensure alert",
          "required": true,
          "description": "Ensure one alert for the specified facility",
          "parameters": [
            {"name": "objectKey", "type": "TYPE_STRING", "description": "Concrete facility key; may be null"},
            {"name": "severity", "type": "TYPE_STRING", "description": "Alert severity"}
          ]
        }
      ]
    }
  ],
  "interfaceImplementations": [
    {
      "interface": "Facility",
      "className": "airport",
      "attributes": {
        "code": "airport_code",
        "name": "airport_name"
      },
      "relationships": {
        "facility_has_alert": {
          "relation": "airport_has_alert",
          "targetClass": "alert"
        }
      },
      "actions": {
        "ensureAlert": "<actionId>"
      }
    }
  ]
}
```

### Three relationship implementations: `fk`, `n:n`, `graph`

- **`fk`**: one side holds the other's primary key; `fromField` and `toField` are real columns joined via `fromClass.fromField = toClass.toField`.
- **`n:n`**: implemented through a bridge table. `fromField`/`toField` name each side's primary key, `linkTable` names the bridge table, and `linkTableFromField`/`linkTableToField` name the two distinct key columns in the bridge table. `set-ontomap` saves semantics only; supported relational adapters create a missing bridge table through explicit `materialize`, and only unsupported adapters fall back to a schema proposal. Relational adapters join through the bridge table and reject many-to-many data declared as `fk`; graph adapters (such as Neo4j) implement `n:n` as native edges without materializing `linkTable`.
- **`graph`**: native edges in a graph source; no `fromField`/`toField` required.

Example `n:n` definition:

```json
{
  "relationshipDefs": {
    "student_has_guardian": {
      "fromClass": "student",
      "toClass": "guardian",
      "type": "n:n",
      "fromField": "id",
      "toField": "id",
      "linkTable": "student_guardian_link",
      "linkTableFromField": "student_id",
      "linkTableToField": "guardian_id",
      "desc": "has guardian"
    }
  }
}
```

Physical bridge table (supported relational adapters create it through `materialize`; use `propose-schema` only when materialization is unavailable):

```sql
CREATE TABLE student_guardian_link (
  student_id varchar NOT NULL,
  guardian_id varchar NOT NULL,
  PRIMARY KEY (student_id, guardian_id)
);
```

When verifying `n:n`, query in both directions (`student -> guardian` and `guardian -> student`) and confirm the bridge table has no duplicate pairs.

### Name relationships as subject–verb–object predicates

Write every relationship's `desc` as a **predicate** (verb phrase) that holds from `fromClass` to `toClass`, not a noun phrase concatenating both class names:

| Write this (predicate) | Avoid this (noun phrase) |
| --- | --- |
| `belongs to` | `employee and department` |
| `located in` | `company-city relation` |
| `contains` | `order items` |
| `is parent of` | `parent-child` |
| `manages` | `manager` |

- Read "`fromClass` + `desc` + `toClass`" as a natural subject–verb–object clause with the right actor: `emp --belongs to--> dept`, or reversed as `dept --contains--> emp`.
- Keep direction consistent across the model: flows point from actor/cause to target/result (`customer --submits--> order`); membership points from part to whole (`belongs to`). Avoid passive wording ("by…", "from…"); make the active party the subject.
- Converge synonyms: one verb carries one meaning model-wide instead of mixing near-synonyms unless business questions distinguish them.
- Keep `desc` purely to the predicate—do not repeat endpoint class names or append parenthetical scope notes.
- For self-relationships and multiple relationships between the same pair of classes, distinguish direction and role via the predicate (`manages`, `reports to`, `is project manager of`, `is member of`).
- Write short phrases in the model's response language, not full sentences. These rules apply only to relationship keys and `desc`; `datasetDesc`, class `desc`, and attribute `desc` remain business descriptions with nouns, units, and enumerations.

### Minimal ontomap example

```json
{
  "datasetDesc": "Employees and departments",
  "classList": ["dept", "emp"],
  "classDefs": [
    {
      "name": "dept",
      "showName": "Department",
      "desc": "A department within the organization",
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "Department primary key",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "name",
          "showName": "Name",
          "desc": "Department name",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": false
        }
      ]
    },
    {
      "name": "emp",
      "showName": "Employee",
      "desc": "An active employee",
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "Employee primary key",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "dept_id",
          "showName": "Department",
          "desc": "Department ID",
          "type": "varchar",
          "bizzKey": false,
          "enable": true,
          "primaryKey": false
        },
        {
          "name": "age",
          "showName": "Age",
          "desc": "Age in years",
          "type": "int",
          "bizzKey": false,
          "enable": true,
          "primaryKey": false
        }
      ]
    }
  ],
  "relationshipDefs": {
    "emp_belongs_to_dept": {
      "fromClass": "emp",
      "toClass": "dept",
      "type": "fk",
      "desc": "belongs to",
      "fromField": "dept_id",
      "toField": "id"
    }
  }
}
```
