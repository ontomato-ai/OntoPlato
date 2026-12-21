package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import java.util.Arrays;
import java.util.List;

/** Declared Interface maintenance operations for the Ontology manager. */
public final class OntologyInterfacePanelDeclarations {
    static final String PATH = "/ontology/interface/panel-operations";
    static final String COPY = "ontology_model_panel";
    static final String INTERFACE = "platform:Interface";
    static final String SAVE_INTERFACE = INTERFACE + ".save";
    static final String DELETE_INTERFACE = "interfaces.delete";
    static final String SAVE_ATTRIBUTE = "interfaceAttributes.save";
    static final String DELETE_ATTRIBUTE = "interfaceAttributes.delete";
    static final String SAVE_RELATIONSHIP = "interfaceRelationships.save";
    static final String DELETE_RELATIONSHIP = "interfaceRelationships.delete";
    static final String SAVE_ACTION = "interfaceActions.save";
    static final String DELETE_ACTION = "interfaceActions.delete";
    static final String SAVE_IMPLEMENTATION = "interfaceImplementations.save";
    static final String DELETE_IMPLEMENTATION = "interfaceImplementations.delete";
    private static final String LABEL = "panels.ontologyModel.";
    private static final String DIALECT = "http://json-schema.org/draft-07/schema#";
    private static final JSONObject TEXT = of("type", "string");
    private static final JSONObject LABEL_TEXT = of("type", "string", "minLength", 1);
    private static final JSONObject NUMBER = of("type", "number");
    private static final JSONObject EMPTY = schema(of());

    private OntologyInterfacePanelDeclarations() {}

    enum Operation {
        SAVE_INTERFACE(OntologyInterfacePanelDeclarations.SAVE_INTERFACE, INTERFACE, "saveInterface",
                interfaceView(), createdResult(INTERFACE), false),
        SAVE_ATTRIBUTE(OntologyInterfacePanelDeclarations.SAVE_ATTRIBUTE, INTERFACE, "saveInterfaceAttribute",
                attributeView(), changedResult(INTERFACE), false),
        SAVE_RELATIONSHIP(OntologyInterfacePanelDeclarations.SAVE_RELATIONSHIP, INTERFACE,
                "saveInterfaceRelationship", relationshipView(), changedResult(INTERFACE), false),
        SAVE_ACTION(OntologyInterfacePanelDeclarations.SAVE_ACTION, INTERFACE,
                "saveInterfaceAction", actionView(), changedResult(INTERFACE), false),
        SAVE_IMPLEMENTATION(OntologyInterfacePanelDeclarations.SAVE_IMPLEMENTATION, INTERFACE,
                "saveInterfaceImplementation", implementationView(), changedResult(INTERFACE), false),
        DELETE_INTERFACE(OntologyInterfacePanelDeclarations.DELETE_INTERFACE, INTERFACE, "deleteInterface",
                "interface", "interfaceDeleted", EMPTY, removedResult(INTERFACE), true),
        DELETE_ATTRIBUTE(OntologyInterfacePanelDeclarations.DELETE_ATTRIBUTE, INTERFACE, "deleteInterfaceAttribute",
                "interface", "interfaceAttributeDeleted", EMPTY, removedResult(INTERFACE), true),
        DELETE_RELATIONSHIP(OntologyInterfacePanelDeclarations.DELETE_RELATIONSHIP, INTERFACE,
                "deleteInterfaceRelationship", "interface", "interfaceRelationshipDeleted", EMPTY,
                removedResult(INTERFACE), true),
        DELETE_ACTION(OntologyInterfacePanelDeclarations.DELETE_ACTION, INTERFACE,
                "deleteInterfaceAction", "interface", "interfaceActionDeleted", EMPTY,
                removedResult(INTERFACE), true),
        DELETE_IMPLEMENTATION(OntologyInterfacePanelDeclarations.DELETE_IMPLEMENTATION, INTERFACE,
                "deleteInterfaceImplementation", "interface", "interfaceImplementationDeleted", EMPTY,
                removedResult(INTERFACE), true);

        final String id;
        final String type;
        final boolean save;
        private final JSONObject declaration;

        Operation(String id, String type, String label, JSONObject resultSchema, JSONObject result, boolean impact) {
            this(id, type, label, null, null, resultSchema, result, impact, false);
        }

        Operation(String id, String type, String label, String target, String done, JSONObject schema,
                JSONObject result, boolean impact) {
            this(id, type, label, target, done, schema, result, impact, false);
        }

        Operation(String id, String type, String label, String target, String done, JSONObject schema,
                JSONObject result, boolean impact, boolean refusals) {
            this.id = id;
            this.type = type;
            this.save = target == null;
            String path = PATH + "/" + id;
            declaration = of("id", id, "kind", save ? "form.save" : "action", "effect", "write", "batch", false,
                    "objectType", type, "labelKey", LABEL + "operations." + label,
                    "requiredManagement", OntologyModelController.Operations.CHANGE,
                    "target", save ? of("source", "draft") : of("source", "input", "input", target),
                    "inputSchema", save ? PanelOperationSchemas.formSaveInput() : EMPTY,
                    "resultSchema", schema,
                    "request", of("path", path + "/write", "body", "call", "response", "ownerReceipt"));
            if (save) declaration.put("create", true);
            else {
                declaration.put("record", of("path", path + "/label", "httpErrors", "ownerCode"));
                declaration.put("doneKey", LABEL + done);
            }
            if (impact) declaration.put("impact", of("fromOwner", true, "path", path + "/impact", "httpErrors", "ownerCode"));
            if (refusals) declaration.put("availability", of("read", "operationRefusals"));
            declaration.put("result", result);
        }
    }

    static Operation operation(String id) {
        return Arrays.stream(Operation.values()).filter(operation -> operation.id.equals(id)).findFirst()
                .orElseThrow(() -> new org.springframework.web.server.ResponseStatusException(
                        org.springframework.http.HttpStatus.NOT_FOUND, "Unknown Interface operation"));
    }

    public static List<Declaration> declarations() {
        return Arrays.stream(Operation.values()).map(operation -> new Declaration(operation.declaration,
                new LabelSource(COPY, LABEL), new LabelSource(COPY, "panels.confirmation."))).toList();
    }

    private static JSONObject changedResult(String... types) {
        return of(
                "valueField", "value",
                "objects", List.of(of("from", "data.changed")),
                "objectTypes", List.of(types),
                "created", of("from", "data.created", "optional", true));
    }

    private static JSONObject createdResult(String type) {
        return changedResult(type);
    }

    private static JSONObject removedResult(String... types) {
        return changedResult(types).fluentPut("removed", List.of(of("from", "data.removed")));
    }

    private static JSONObject schema(JSONObject properties, String... required) {
        var shape = of("type", "object", "properties", properties);
        if (required.length > 0) shape.put("required", List.of(required));
        return shape.fluentPut("additionalProperties", false).fluentPut("$schema", DIALECT);
    }

    private static JSONObject interfaceView() {
        return schema(of("name", TEXT, "showName", TEXT, "desc", TEXT, "displayLabel", LABEL_TEXT,
                        "attributeCount", NUMBER, "relationshipCount", NUMBER, "actionCount", NUMBER,
                        "implementationCount", NUMBER),
                "name", "showName", "desc", "attributeCount", "relationshipCount", "actionCount",
                "implementationCount");
    }

    private static JSONObject attributeView() {
        return schema(of("interfaceName", TEXT, "name", TEXT, "showName", TEXT, "type", TEXT,
                        "required", of("type", "boolean"), "attrDesc", TEXT),
                "interfaceName", "name", "showName", "type", "required", "attrDesc");
    }

    private static JSONObject relationshipView() {
        return schema(of("interfaceName", TEXT, "name", TEXT, "targetKind", TEXT, "targetName", TEXT,
                        "direction", TEXT, "cardinality", TEXT, "required", of("type", "boolean"), "description", TEXT),
                "interfaceName", "name", "targetKind", "targetName", "direction", "cardinality", "required",
                "description");
    }

    private static JSONObject actionView() {
        return schema(of("interfaceName", TEXT, "name", TEXT, "showName", TEXT,
                        "required", of("type", "boolean"), "parameters", of("type", "array"),
                        "description", TEXT),
                "interfaceName", "name", "showName", "required", "parameters", "description");
    }

    private static JSONObject implementationView() {
        return schema(of("interfaceName", TEXT, "className", TEXT, "classNameLabel", TEXT,
                        "attributeMappingCount", NUMBER, "relationshipMappingCount", NUMBER,
                        "actionMappingCount", NUMBER),
                "interfaceName", "className", "classNameLabel", "attributeMappingCount",
                "relationshipMappingCount", "actionMappingCount");
    }
}
