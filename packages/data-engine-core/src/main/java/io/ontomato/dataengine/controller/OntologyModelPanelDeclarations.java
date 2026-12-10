package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import java.util.Arrays;
import java.util.List;

public final class OntologyModelPanelDeclarations {
    static final String PATH = "/ontology/model/panel-operations";
    static final String COPY = "ontology_model_panel";
    static final String OBJECT_TYPE = "platform:ObjectType";
    static final String ATTRIBUTE = "platform:Attribute";
    static final String RELATIONSHIP = "platform:Relationship";
    private static final String LABEL = "panels.ontologyModel.";
    private static final String DIALECT = "http://json-schema.org/draft-07/schema#";
    private static final JSONObject TEXT = of("type", "string");
    private static final JSONObject LABEL_TEXT = of("type", "string", "minLength", 1);
    private static final JSONObject NUMBER = of("type", "number");
    private static final JSONObject BOOLEAN = of("type", "boolean");
    private static final JSONObject EMPTY = schema(of());

    private OntologyModelPanelDeclarations() {}

    enum Operation {
        SAVE_OBJECT_TYPE(OBJECT_TYPE + ".save", OBJECT_TYPE, "saveObjectType", objectTypeView(), false),
        SAVE_ATTRIBUTE(ATTRIBUTE + ".save", ATTRIBUTE, "saveAttribute", attributeView(), true),
        SAVE_RELATIONSHIP(RELATIONSHIP + ".save", RELATIONSHIP, "saveRelationship", relationshipView(), false),
        DELETE_OBJECT_TYPE("objectTypes.delete", OBJECT_TYPE, "deleteObjectType", "objectType", "objectTypeDeleted",
                schema(of("relationships", array(TEXT)), "relationships"), false),
        DELETE_ATTRIBUTE("attributes.delete", ATTRIBUTE, "deleteAttribute", "attribute", "attributeDeleted", EMPTY, true),
        DELETE_RELATIONSHIP("relationships.delete", RELATIONSHIP, "deleteRelationship", "relationship", "relationshipDeleted",
                EMPTY, false),
        SET_PRIMARY_KEY("attributes.setPrimaryKey", ATTRIBUTE, "setPrimaryKey", "attribute", "primaryKeySet",
                schema(of("attributes", array(attributeShape())), "attributes"), true);

        final String id;
        final String type;
        final boolean save;
        private final JSONObject declaration;

        Operation(String id, String type, String label, JSONObject result, boolean impact) {
            this(id, type, label, null, null, result, impact, false);
        }

        Operation(String id, String type, String label, String target, String done, JSONObject result, boolean refusals) {
            this(id, type, label, target, done, result, true, refusals);
        }

        Operation(String id, String type, String label, String target, String done, JSONObject result,
                boolean impact, boolean refusals) {
            this.id = id;
            this.type = type;
            this.save = target == null;
            String path = PATH + "/" + id;
            declaration = of("id", id, "kind", save ? "form.save" : "action", "effect", "write", "batch", false,
                    "objectType", type, "labelKey", LABEL + "operations." + label,
                    "permission", OntologyModelController.Operations.CHANGE,
                    "target", save ? of("source", "draft") : of("source", "input", "input", target),
                    "inputSchema", save ? PanelOperationSchemas.formSaveInput() : EMPTY,
                    "resultSchema", result,
                    "request", of("path", path + "/write", "body", "call", "ownerReceipt", true));
            if (save) declaration.put("create", true);
            else {
                declaration.put("record", of("path", path + "/label"));
                declaration.put("doneKey", LABEL + done);
            }
            if (impact) declaration.put("impact", of("fromOwner", true, "path", path + "/impact"));
            if (refusals) declaration.put("availability", of("kind", "targetRefusals", "read", "operationRefusals"));
        }
    }

    static Operation operation(String id) {
        return Arrays.stream(Operation.values()).filter(operation -> operation.id.equals(id)).findFirst()
                .orElseThrow(() -> new org.springframework.web.server.ResponseStatusException(
                        org.springframework.http.HttpStatus.NOT_FOUND, "Unknown ontology model operation"));
    }

    public static List<Declaration> declarations() {
        return Arrays.stream(Operation.values()).map(operation -> new Declaration(operation.declaration,
                new LabelSource(COPY, LABEL), new LabelSource(COPY, "panels.confirmation."))).toList();
    }

    private static JSONObject schema(JSONObject properties, String... required) {
        return shape(properties, required).fluentPut("$schema", DIALECT);
    }

    private static JSONObject shape(JSONObject properties, String... required) {
        var shape = of("type", "object", "properties", properties);
        if (required.length > 0) shape.put("required", List.of(required));
        return shape.fluentPut("additionalProperties", false);
    }

    private static JSONObject array(JSONObject items) {
        return of("type", "array", "items", items);
    }

    private static JSONObject objectTypeView() {
        return schema(of("className", TEXT, "showName", TEXT, "displayLabel", LABEL_TEXT, "classDesc", TEXT,
                        "attributeCount", NUMBER, "businessKeyCount", NUMBER, "relationshipCount", NUMBER,
                        "primaryKey", shape(of("status", TEXT, "count", of("type", "integer", "minimum", 0),
                                "name", TEXT, "showName", TEXT), "status", "count"),
                        "searchableAttributes", array(TEXT)),
                "className", "showName", "displayLabel", "classDesc", "attributeCount", "businessKeyCount",
                "relationshipCount", "primaryKey");
    }

    private static JSONObject attributeView() {
        return attributeShape().fluentPut("$schema", DIALECT);
    }

    private static JSONObject attributeShape() {
        var option = shape(of("value", of("type", List.of("string", "number")), "label", LABEL_TEXT,
                "tone", of("type", "string", "enum", List.of("default", "info", "success", "warning", "danger"))),
                "value", "label");
        return shape(of("className", TEXT, "name", TEXT, "showName", TEXT, "type", TEXT,
                        "attrDesc", TEXT, "enable", BOOLEAN, "businessKey", BOOLEAN, "primaryKey", BOOLEAN,
                        "options", array(option)),
                "className", "name", "showName", "type", "attrDesc", "enable", "businessKey", "primaryKey");
    }

    private static JSONObject relationshipView() {
        return schema(of("relationship", TEXT, "fromclass", TEXT, "toclass", TEXT, "desc", TEXT, "fromField", TEXT,
                        "toField", TEXT, "fromShowName", TEXT, "toShowName", TEXT),
                "relationship", "fromclass", "toclass", "desc", "fromField", "toField");
    }
}
