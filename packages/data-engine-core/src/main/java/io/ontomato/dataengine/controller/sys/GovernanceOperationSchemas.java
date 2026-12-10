package io.ontomato.dataengine.controller.sys;

import com.alibaba.fastjson2.JSONObject;
import java.util.List;

import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.paneloperations.PanelOperationSchemas.formSaveInput;
import static io.ontomato.dataengine.paneloperations.PanelOperationSchemas.runtimeObject;

/** JSON Schema shapes shared by the governance operation declarations. */
final class GovernanceOperationSchemas {
    private static final String DIALECT = "http://json-schema.org/draft-07/schema#";
    static final JSONObject ID = of("type", "string", "minLength", 1);
    static final JSONObject BOOLEAN = of("type", "boolean");
    static final JSONObject COUNT = of("type", "integer", "minimum", 0);
    static final JSONObject EMPTY = schema(of());
    static final JSONObject SAVED_ID = object(of("id", ID), true, "id").fluentPut("$schema", DIALECT);
    static final JSONObject SAVE = formSaveInput();
    static final JSONObject JSON_RESULT = schema(of(
            "kind", of("type", "string", "const", "json"),
            "value", runtimeObject("#/properties/value/additionalProperties")), "kind", "value");

    private GovernanceOperationSchemas() {}

    static JSONObject schema(JSONObject properties, String... required) {
        return object(properties, false, required).fluentPut("$schema", DIALECT);
    }

    static JSONObject counts(boolean additionalProperties, String... names) {
        var properties = of();
        for (String name : names) properties.put(name, COUNT);
        return object(properties, additionalProperties, names).fluentPut("$schema", DIALECT);
    }

    private static JSONObject object(JSONObject properties, boolean additionalProperties, String... required) {
        var result = of("type", "object", "properties", properties, "additionalProperties", additionalProperties);
        if (required.length > 0) result.put("required", List.of(required));
        return result;
    }

    static JSONObject array(JSONObject items) {
        return of("type", "array", "items", items);
    }

    private static JSONObject ref(String pointer) {
        return of("$ref", pointer);
    }

    static JSONObject pendingSummary() {
        var policy = object(of("policyId", ID, "policyName", ID,
                "typeLabel", of("type", List.of("string", "null")), "count", COUNT), false, "policyId", "policyName", "count");
        return schema(of("total", COUNT, "policies", array(policy)), "total", "policies");
    }

    static JSONObject membershipResult(boolean includesLock) {
        var properties = of("id", ID, "orgId", ID, "userId", ID);
        if (includesLock) properties.put("locked", BOOLEAN);
        properties.put("record", runtimeObject("#/properties/record/additionalProperties"));
        return schema(properties, properties.keySet().toArray(String[]::new));
    }

    static JSONObject inspectAccess(boolean includesSubject) {
        var firstId = ref(includesSubject ? "#/properties/subjectId" : "#/properties/entryId");
        var properties = includesSubject ? of("subjectId", ID) : of();
        properties.put("entryId", includesSubject ? firstId : ID);
        properties.put("actionTargets", array(object(of(
                        "actionId", firstId, "className", firstId, "objectId", firstId,
                        "fields", runtimeObject("#/properties/actionTargets/items/properties/fields/additionalProperties")),
                        false, "actionId", "className", "objectId")));
        if (includesSubject) {
            return schema(properties, "subjectId", "entryId");
        }
        return schema(properties, "entryId");
    }

    static JSONObject policyGrantInput(boolean includesPolicy) {
        var firstId = ref(includesPolicy ? "#/properties/policyId" : "#/properties/entryIds/items");
        var properties = includesPolicy ? of("policyId", ID) : of();
        properties.put("entryIds", array(includesPolicy ? firstId : ID));
        properties.put("acceptedObjects", array(object(of(
                        "kind", firstId, "id", of("type", "string"), "verb", firstId,
                        "scope", grantScope("#/properties/acceptedObjects/items/properties/scope")),
                        false, "kind", "id", "verb")));
        if (includesPolicy) {
            return schema(properties, "policyId", "entryIds", "acceptedObjects");
        }
        return schema(properties, "entryIds", "acceptedObjects");
    }

    static JSONObject pendingResolutions() {
        return schema(of("resolutions", array(object(of(
                "id", of("type", "integer", "exclusiveMinimum", 0), "confirm", BOOLEAN,
                "scope", grantScope("#/properties/resolutions/items/properties/scope")),
                false, "id", "confirm"))), "resolutions");
    }

    static JSONObject changeObjectPermissionInput() {
        var nullableString = of("type", List.of("string", "null"));
        var nullableBoolean = of("type", List.of("boolean", "null"));
        return schema(of(
                "kind", of("type", "string", "enum", List.of(
                        "PANEL", "PROJECTION", "COMPONENT", "AGENT", "METRIC",
                        "READ_FUNCTION", "TRIGGER", "ACTION", "WORKFLOW", "WRITE_FUNCTION", "APPLICATION")),
                "id", ID,
                "action", of("type", "string", "enum", List.of("setDomainWide", "setPolicyGrant", "removePolicyGrant")),
                "policyId", nullableString,
                "level", nullableString,
                "enabled", nullableBoolean,
                "execute", nullableBoolean,
                "scope", grantScope("#/properties/scope"),
                "scopes", of("anyOf", List.of(
                        array(grantScope("#/properties/scopes/anyOf/0/items")),
                        of("type", "null"))),
                "edit", nullableBoolean),
                "kind", "id", "action");
    }

    static JSONObject changeObjectPermissionResult() {
        return schema(of(
                "kind", ID,
                "id", ID,
                "policyId", ID,
                "action", ID,
                "changed", BOOLEAN),
                "kind", "id", "policyId", "action", "changed");
    }

    private static JSONObject grantScope(String scopePointer) {
        var all = object(of(
                "kind", of("type", "string", "const", "all"),
                "className", of("type", "null"), "field", of("type", "null")), false, "kind");
        var selected = object(of(
                "kind", of("type", "string", "enum", List.of(
                        "self_organization", "self_subtree", "self_descendants", "initiated_by_self", "assigned_to_self")),
                "className", ID, "field", ref(scopePointer + "/anyOf/0/anyOf/1/properties/className")),
                false, "kind", "className", "field");
        return of("anyOf", List.of(of("anyOf", List.of(all, selected)), of("type", "null")));
    }
}
