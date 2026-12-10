package io.ontomato.dataengine.paneloperations;

import com.alibaba.fastjson2.JSONObject;
import java.util.List;

import static com.alibaba.fastjson2.JSONObject.of;

/** Shapes shared by owners that accept the standard panel form submission. */
public final class PanelOperationSchemas {
    private PanelOperationSchemas() {}

    public static JSONObject formSaveInput() {
        return of("type", "object", "properties", of(
                "values", runtimeObject("#/properties/values/additionalProperties"),
                "submittedFields", of("type", "array", "items", of("type", "string", "pattern", "^(?:\\/(?:[^~/]|~[01])*)+$"))),
                "additionalProperties", false, "required", List.of("values"), "$schema", "http://json-schema.org/draft-07/schema#");
    }

    public static JSONObject runtimeObject(String valuePointer) {
        var reference = of("$ref", valuePointer);
        return of("type", "object", "additionalProperties", of("anyOf", List.of(
                of("type", "null"), of("type", "boolean"), of("type", "number"), of("type", "string"),
                of("type", "array", "items", reference), of("type", "object", "additionalProperties", reference))));
    }
}
