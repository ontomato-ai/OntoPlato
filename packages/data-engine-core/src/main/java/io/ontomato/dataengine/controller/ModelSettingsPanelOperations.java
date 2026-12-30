package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.paneloperations.PanelOperationSchemas;
import io.ontomato.dataengine.service.ModelSettingsPanelCopy;
import java.util.List;
import org.springframework.context.i18n.LocaleContextHolder;

import static com.alibaba.fastjson2.JSONObject.of;

final class ModelSettingsPanelOperations {
    static final String PATH = "/internal/panel/model-settings";
    static final String DISCOVER_PATH = PATH + "/discover";
    static final String TEST_PATH = PATH + "/test";
    static final String WRITE = PATH + "/{operation:save-connection|delete-connection|add-model|save-model|delete-model|save-usage}";
    static final String IMPACT = PATH + "/impact/{operation:delete-connection|save-model|delete-model|save-usage}";
    static final String CONNECTION = "platform:ModelConnection";
    static final String ENTRY = "platform:ModelEntry";
    static final String USAGE = "platform:ModelUsage";
    static final String COPY = "panels.modelSettings.";
    private static final String BUNDLE = "model_settings_operations";
    private static final String SCHEMA = "http://json-schema.org/draft-07/schema#";
    private static final String TITLE = ModelSettingsPanelCopy.USAGE_TITLE;
    private static final JSONObject EMPTY = schema(of(), List.of());
    private static final JSONObject NAME = of("type", "string", "minLength", 1);
    private static final JSONObject STRING = of("type", "string");
    private static final JSONObject ID = schema(of("id", NAME), List.of("id"));
    private static final List<String> LIBRARY = List.of(CONNECTION, ENTRY, USAGE);
    private static final JSONObject TARGET = of("from", "target");

    private ModelSettingsPanelOperations() {}

    static List<Declaration> declarations() {
        var saveConnection = form(CONNECTION + ".save", CONNECTION, "saveConnection", "save-connection",
                ID, result(LIBRARY, List.of(identity("data.id", CONNECTION)), List.of("id")))
                .fluentPut("create", true);
        var deleteConnection = delete("modelConnections.delete", CONNECTION, "deleteConnection", "delete-connection",
                "connection", List.of(TARGET));
        var add = form("modelConnections.addModel", CONNECTION, "addModel", "add-model",
                ID, result(LIBRARY, List.of(TARGET), List.of("id"))
                        .fluentPut("created", identity("data.id", ENTRY)))
                .fluentPut("formBinding", "operation");
        var save = form(ENTRY + ".save", ENTRY, "saveModel", "save-model",
                ID, result(LIBRARY, List.of(identity("data.id", ENTRY), identity("data.connection", CONNECTION)), List.of("id")))
                .fluentPut("impact", impact("save-model").fluentPut("nullable", true));
        var delete = delete("modelEntries.delete", ENTRY, "deleteModel", "delete-model",
                "model", List.of(TARGET, identity("data.connection", CONNECTION)));
        var usage = form(USAGE + ".save", USAGE, "saveUsage", "save-usage", usageSchema(),
                of("objectTypes", List.of(USAGE, CONNECTION, ENTRY), "objects", List.of(TARGET)))
                .fluentPut("impact", impact("save-usage").fluentPut("nullable", true));
        var discover = read("modelConnections.discover", "discoverModels", "discover", ModelSettingsController.DISCOVER,
                schema(of("draft", PanelOperationSchemas.runtimeObject("#/properties/draft/additionalProperties"),
                        "parameters", of("$ref", "#/properties/draft")), List.of("draft")),
                object(of("models", of("type", "array", "items", object(of("id", NAME), List.of("id")))), List.of("models")));
        var test = read("modelConnections.test", "testModel", "test", ModelSettingsController.TEST,
                testInput(), of("anyOf", List.of(
                        object(of("type", literal("chat"), "content", STRING), List.of("type", "content")),
                        object(of("type", literal("transcription"), "text", STRING), List.of("type", "text")),
                        object(of("type", literal("embedding"), "dimensions", of("type", "integer", "exclusiveMinimum", 0)),
                                List.of("type", "dimensions")),
                        object(of("type", literal("rerank"), "order", of("type", "array", "items", of("type", "integer")),
                                "relevance", of("type", "object", "additionalProperties", of("type", "number"))),
                                List.of("type", "order", "relevance")))));
        var labels = new LabelSource(BUNDLE, COPY + "operations.");
        return List.of(saveConnection, deleteConnection, discover, test, add, save, delete, usage).stream()
                .map(operation -> new Declaration(operation, labels, ModelSettingsPanelCopy.USAGE_TITLE_SOURCE)).toList();
    }

    private static JSONObject form(String id, String type, String label, String path, JSONObject shape, JSONObject result) {
        return operation(id, type, label, "form.save", "write", of("source", "draft"),
                PanelOperationSchemas.formSaveInput(), shape, ModelSettingsController.CHANGE)
                .fluentPut("request", write(path)).fluentPut("result", result);
    }

    private static JSONObject delete(String id, String type, String label, String path, String input,
            List<JSONObject> objects) {
        return operation(id, type, label, "action", "write", of("source", "input", "input", input),
                EMPTY, EMPTY, ModelSettingsController.CHANGE)
                .fluentPut("request", write(path))
                .fluentPut("record", of("path", PATH + "/label", "failureCode", "MODEL_SETTINGS_UNAVAILABLE", "failureKey", TITLE,
                        "authErrors", "preserve"))
                .fluentPut("impact", impact(path))
                .fluentPut("result", result(LIBRARY, objects, List.of()).fluentPut("removed", List.of(TARGET)));
    }

    private static JSONObject read(String id, String label, String path, String permission, JSONObject input, JSONObject value) {
        return operation(id, CONNECTION, label, "action", "read", of("source", "none"), input,
                schema(of("kind", literal("json"), "value", value), List.of("kind", "value")), permission)
                .fluentPut("readTarget", "none")
                .fluentPut("request", of("path", PATH + "/" + path, "body", "input",
                        "response", "ownerReceipt", "authErrors", "preserve"));
    }

    private static JSONObject operation(String id, String type, String label, String kind, String effect, JSONObject target,
            JSONObject input, JSONObject output, String permission) {
        return of("id", id, "objectType", type, "labelKey", COPY + "operations." + label, "kind", kind, "effect", effect,
                "target", target, "batch", false, "requiredManagement", permission, "inputSchema", input, "resultSchema", output);
    }

    private static JSONObject write(String operation) {
        return of("path", PATH + "/" + operation, "body", "call", "response", "ownerReceipt", "authErrors", "preserve");
    }

    private static JSONObject impact(String operation) {
        return of("path", PATH + "/impact/" + operation, "fromOwner", true, "failureCode", "MODEL_SETTINGS_UNAVAILABLE",
                "failureKey", TITLE, "authErrors", "preserve");
    }

    private static JSONObject result(List<String> types, List<JSONObject> objects, List<String> fields) {
        return of("objectTypes", types, "objects", objects, "fields", fields);
    }

    private static JSONObject identity(String from, String type) {
        return of("from", from, "objectType", type);
    }

    private static JSONObject object(JSONObject properties, List<String> required) {
        var shape = of("type", "object", "properties", properties, "additionalProperties", false);
        if (!required.isEmpty()) shape.put("required", required);
        return shape;
    }

    private static JSONObject schema(JSONObject properties, List<String> required) {
        return object(properties, required).fluentPut("$schema", SCHEMA);
    }

    private static JSONObject literal(String value) {
        return of("type", "string", "const", value);
    }

    private static JSONObject testInput() {
        return of("anyOf", List.of(
                object(of("draft", PanelOperationSchemas.runtimeObject("#/anyOf/0/properties/draft/additionalProperties"),
                        "parameters", object(of("modelName", NAME, "prompt", STRING), List.of("modelName"))),
                        List.of("draft", "parameters")),
                object(of("modelName", of("$ref", "#/anyOf/0/properties/parameters/properties/modelName"),
                        "prompt", STRING), List.of("modelName"))), "$schema", SCHEMA);
    }

    private static JSONObject usageSchema() {
        return schema(of("defaultSelection", object(of(
                        "modelId", of("anyOf", List.of(NAME, of("type", "null"))),
                        "reasoningLevel", of("type", "string", "enum", ModelUsagePanelReads.reasoningLevels())), List.of()),
                "embeddingModel", of("type", List.of("string", "null")),
                "transcriptionModel", of("type", List.of("string", "null")),
                "knowledgeVisionModel", of("type", List.of("string", "null")),
                "taskSelections", of("type", "object", "additionalProperties", of("$ref", "#/properties/defaultSelection"))),
                List.of());
    }

    static String text(String key, Object... parameters) {
        return PanelOperationBundles.format(BUNDLE, LocaleContextHolder.getLocale(), key, parameters);
    }
}
