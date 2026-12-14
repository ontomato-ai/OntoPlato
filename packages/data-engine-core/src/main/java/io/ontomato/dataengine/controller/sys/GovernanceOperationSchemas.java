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

    static JSONObject membershipResult(boolean includesLock) {
        var properties = of("id", ID, "orgId", ID, "userId", ID);
        if (includesLock) properties.put("locked", BOOLEAN);
        properties.put("record", runtimeObject("#/properties/record/additionalProperties"));
        return schema(properties, properties.keySet().toArray(String[]::new));
    }
}
