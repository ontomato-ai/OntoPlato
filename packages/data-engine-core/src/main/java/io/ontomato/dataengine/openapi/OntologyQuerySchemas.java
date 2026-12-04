package io.ontomato.dataengine.openapi;

/** Wire schemas for the public query handlers that accept or return dynamic JSON. */
final class OntologyQuerySchemas {
  private OntologyQuerySchemas() {}

  static final String JSON_SCHEMAS = """
      {
        "Overview": {
          "type": "object", "required": ["description", "classes", "relationships"],
          "properties": {
            "description": {"type": "string"},
            "classes": {"type": "array", "items": {
              "type": "object", "required": ["name"],
              "properties": {"name": {"type": "string"}, "description": {"type": ["string", "null"]}}
            }},
            "relationships": {"type": "array", "items": {
              "type": "object", "required": ["name", "from", "to"],
              "properties": {
                "name": {"type": "string"}, "from": {"type": "string"}, "to": {"type": "string"},
                "description": {"type": ["string", "null"]}
              }
            }}
          }
        },
        "SchemaRequest": {
          "type": "object", "required": ["classNames"],
          "properties": {"classNames": {"type": "array", "minItems": 1, "items": {"type": "string"}}}
        },
        "OntologySchema": {
          "type": "object", "required": ["classes", "relationships"],
          "properties": {
            "classes": {"type": "array", "items": {
              "type": "object", "required": ["className", "attrs"],
              "properties": {
                "className": {"type": "string"}, "classDesc": {"type": ["string", "null"]},
                "attrs": {"type": "array", "items": {"$ref": "#/components/schemas/Attribute"}}
              }
            }},
            "relationships": {"type": "array", "items": {
              "type": "object", "required": ["name", "fromclass", "toclass"],
              "properties": {
                "name": {"type": "string"}, "fromclass": {"type": "string"}, "toclass": {"type": "string"},
                "fromField": {"type": ["string", "null"]}, "toField": {"type": ["string", "null"]},
                "desc": {"type": ["string", "null"]}
              }
            }}
          }
        },
        "Attribute": {
          "type": "object", "required": ["name", "type"],
          "properties": {
            "name": {"type": "string"}, "type": {"type": "string"}, "primaryKey": {"type": ["boolean", "null"]},
            "attrDesc": {"type": ["string", "null"]}, "indicators": {},
            "options": {"type": "array", "items": {}}
          }
        },
        "DistinctValuesRequest": {
          "type": "object", "required": ["className", "attribute", "limit"],
          "properties": {
            "className": {"type": "string"}, "attribute": {"type": "string", "description": "A visible varchar or text attribute"},
            "like": {"type": ["string", "null"], "description": "Optional text filter"},
            "limit": {"$ref": "#/components/schemas/QueryLimit"}
          }
        },
        "DistinctValues": {
          "type": "object", "required": ["values", "displayedCount"],
          "properties": {
            "values": {"type": "array", "items": {"type": ["string", "null"]}},
            "displayedCount": {"type": "integer", "minimum": 0},
            "truncation": {"$ref": "#/components/schemas/OptionalTruncation"}
          }
        },
        "DslRequest": {
          "type": "object", "required": ["dsl"], "additionalProperties": false,
          "properties": {"dsl": {
            "type": "object", "minProperties": 1,
            "description": "One read-only DSL query. See the Ontology DSL Specification in the ontoplato-query skill shipped with your instance."
          }},
          "externalDocs": {
            "description": "Ontology DSL specification in the query skill",
            "url": "https://github.com/ontomato-ai/OntoPlato/blob/main/skills/en/ontoplato-query/SKILL.md#ontology-dsl-specification"
          }
        },
        "DslResult": {
          "type": "object", "required": ["data"],
          "properties": {
            "data": {"type": "array", "minItems": 1, "maxItems": 1, "items": {
              "type": "object", "required": ["answer"],
              "properties": {
                "answer": {"$ref": "#/components/schemas/ResultRows"},
                "truncated": {"const": true}, "rowLimit": {"type": "integer", "minimum": 1},
                "truncationHint": {"type": "string"}
              }
            }},
            "sourceAnalysis": {"type": "object", "description": "Query source lineage"}
          }
        },
        "KnowledgeSearchRequest": {
          "type": "object", "required": ["limit"],
          "properties": {"query": {"type": "string"}, "limit": {"$ref": "#/components/schemas/QueryLimit"}}
        },
        "KnowledgeSearch": {
          "type": "object", "required": ["items"],
          "properties": {"items": {"type": "array", "items": {
            "type": "object", "required": ["id", "text"],
            "properties": {
              "id": {"type": "string"}, "text": {"type": "string"}, "title": {"type": ["string", "null"]},
              "modifiedAt": {"type": ["string", "null"], "format": "date-time"}
            }
          }}}
        },
        "MetricSearchRequest": {
          "type": "object", "required": ["limit"],
          "properties": {
            "query": {"type": "string"}, "limit": {"$ref": "#/components/schemas/QueryLimit"},
            "cursor": {"type": ["string", "null"], "description": "Pass the previous page's nextCursor"},
            "classNames": {"type": "array", "items": {"type": "string"}}
          }
        },
        "MetricSearch": {
          "type": "object", "required": ["items"],
          "properties": {
            "nextCursor": {"type": ["string", "null"], "description": "Omitted or null on the final page"},
            "items": {"type": "array", "items": {
              "type": "object", "required": ["id", "revision", "name", "function", "sourceAnalysis", "context"],
              "properties": {
                "id": {"type": "string"}, "revision": {"type": "string"}, "name": {"type": "string"},
                "description": {"type": ["string", "null"]}, "status": {"type": "string"},
                "function": {"type": "object", "description": "Saved metric definition including its parameter declarations"},
                "bindings": {"type": ["array", "null"], "items": {"$ref": "#/components/schemas/MetricPreset"}},
                "sourceAnalysis": {"type": "object", "description": "Metric source lineage"},
                "context": {"type": "object", "description": "Classes, fields and parameter sources used by the metric"}
              }
            }}
          }
        },
        "MetricRecallRequest": {
          "type": "object", "required": ["question"], "additionalProperties": false,
          "properties": {"question": {"type": "string", "pattern": "\\\\S"}}
        },
        "MetricRecall": {
          "type": "object", "required": ["items"],
          "properties": {"items": {"type": "array", "items": {
            "type": "object", "required": ["id", "revision", "name"],
            "properties": {
              "id": {"type": "string"}, "revision": {"type": "string"}, "name": {"type": "string"},
              "description": {"type": ["string", "null"]}, "logic": {"type": ["string", "null"]},
              "parameterDefs": {"type": ["array", "null"], "items": {"type": "object"}},
              "preset": {"anyOf": [{"$ref": "#/components/schemas/MetricPreset"}, {"type": "null"}]}
            }
          }}}
        },
        "MetricPreset": {
          "type": "object", "required": ["id", "name"],
          "properties": {
            "id": {"type": "string"}, "name": {"type": "string"}, "description": {"type": ["string", "null"]},
            "parameters": {"type": "object", "description": "Values keyed by metric parameter name"}
          }
        },
        "MetricExecuteRequest": {
          "type": "object", "required": ["id", "revision"],
          "properties": {
            "id": {"type": "string", "pattern": "\\\\S"},
            "revision": {"type": "string", "pattern": "\\\\S", "description": "Revision from metric search or recall"},
            "parameters": {"type": ["object", "null"], "description": "Values keyed by metric parameter name"},
            "bindingId": {"type": ["string", "null"], "description": "Optional stored parameter preset ID"}
          }
        },
        "MetricResult": {
          "type": "object", "required": ["receiptId", "executedAt", "recipe", "columns", "rows", "sourceAnalysis"],
          "properties": {
            "receiptId": {"type": "string", "format": "uuid"},
            "executedAt": {"type": "string", "format": "date-time"},
            "recipe": {"type": "object", "description": "Executed metric revision and resolved input values"},
            "columns": {"type": "array", "items": {
              "type": "object", "required": ["key"],
              "properties": {"key": {"type": "string"}, "label": {"type": ["string", "null"]}, "type": {"type": ["string", "null"]}}
            }},
            "rows": {"$ref": "#/components/schemas/ResultRows"},
            "sourceAnalysis": {"type": "object", "description": "Metric result lineage"},
            "truncation": {"$ref": "#/components/schemas/OptionalTruncation"}
          }
        },
        "QueryLimit": {"type": "integer", "minimum": 1, "maximum": 100},
        "ResultRows": {"type": "array", "items": {"type": "object", "description": "A row keyed by output field"}},
        "OptionalTruncation": {
          "type": ["object", "null"], "required": ["truncated", "rowLimit", "truncationHint"],
          "properties": {
            "truncated": {"const": true}, "rowLimit": {"type": "integer", "minimum": 1}, "truncationHint": {"type": "string"}
          }
        },
        "QueryError": {
          "anyOf": [
            {"type": "object", "required": ["error"],
             "properties": {"error": {
               "type": "object", "required": ["code", "message"],
               "properties": {"code": {"type": "string"}, "message": {"type": "string"}}
             }}},
            {"type": "object", "required": ["code", "message"],
             "properties": {"code": {"type": ["string", "integer"]}, "message": {"type": "string"}}}
          ]
        },
        "LoginError": {
          "anyOf": [
            {"$ref": "#/components/schemas/QueryError"},
            {"type": "object", "required": ["code", "msg"],
             "properties": {"code": {"const": 401}, "msg": {"type": "string"}}}
          ]
        }
      }
      """;
}
