package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONException;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import java.net.URI;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;

import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.controller.ModelSettingsPanelOperations.COPY;
import static io.ontomato.dataengine.controller.ModelSettingsPanelOperations.text;

final class ModelSettingsPanelValues {
    private static final Pattern POINTER = Pattern.compile("^(?:/(?:[^~/]|~[01])*)+$");
    private static final Pattern CONNECTION_NAME = Pattern.compile("[^/\\s\\p{Z}]+");
    private static final Pattern INTERPOLATION = Pattern.compile("\\$(?:\\{|[A-Za-z_])");
    private static final List<String> OVERRIDES = List.of("capabilities", "reasoningWire", "reasoningLevels");
    private static final Set<String> CAPABILITIES = Set.of("vision", "reasoning", "toolUse");
    private static final List<String> LEVELS = ModelUsagePanelReads.reasoningLevels();
    private static final String DIRECTORY = "@directory";
    static final String NO_MODEL = "@none";

    private ModelSettingsPanelValues() {}

    record Target(String kind, String objectType, String primaryKey) {
        boolean draft() {
            return "draft".equals(kind);
        }

        String selected(String type) {
            if (!"object".equals(kind) || !type.equals(objectType) || primaryKey == null || primaryKey.isBlank()) {
                throw AgentHttpException.invalid("Invalid model settings target");
            }
            return primaryKey;
        }
    }

    record Submission(Map<String, Object> values, List<String> submittedFields) {
        JSONObject patch(JSONObject saved) {
            if (values == null || submittedFields != null && submittedFields.stream().anyMatch(
                    path -> path == null || !POINTER.matcher(path).matches())) {
                throw AgentHttpException.invalid("Invalid model settings form submission");
            }
            var draft = new JSONObject(values);
            if (submittedFields != null) return PanelFormFields.withSubmitted(saved, draft, submittedFields);
            var merged = new JSONObject(saved);
            merged.putAll(draft);
            return merged;
        }
    }

    record Call(Target target, Submission input) {}
    record Calls(List<Call> calls) {
        Call single() {
            if (calls == null || calls.size() != 1 || calls.getFirst() == null) {
                throw AgentHttpException.invalid("Expected one model settings operation");
            }
            return calls.getFirst();
        }
    }

    record Draft(String name, JSONObject value, List<JSONObject> errors) {}

    record ModelDraft(String name, JSONObject value, List<JSONObject> errors, boolean vision) {}

    static JSONObject settingsWrite(JSONObject settings) {
        var write = of("connections", new JSONObject(settings.getJSONObject("connections")),
                "models", new JSONObject(settings.getJSONObject("models")),
                "defaultModel", settings.get("defaultModel"), "embeddingModel", settings.get("embeddingModel"),
                "transcriptionModel", settings.get("transcriptionModel"), "knowledgeVisionModel", settings.get("knowledgeVisionModel"));
        if (settings.containsKey("defaultReasoningLevel")) write.put("defaultReasoningLevel", settings.get("defaultReasoningLevel"));
        return write;
    }

    static JSONObject field(String path, String code, String key, Object... parameters) {
        return of("field", path, "code", code, "message", text(key, parameters));
    }

    static JSONObject refusal(String code, List<JSONObject> fields) {
        return of("kind", "refusal", "code", code, "message", fields.getFirst().getString("message"), "errors", fields);
    }

    private static JSONObject required(String path) {
        return field(path, "required", "validation.field.required");
    }

    static JSONObject invalidOption(String path) {
        return field(path, "invalid_option", "validation.field.invalidOption");
    }

    static boolean validConnectionName(String name) {
        return name != null && CONNECTION_NAME.matcher(name).matches();
    }

    static Draft connection(Submission input, JSONObject settings, String current) {
        var library = settings.getJSONObject("connections");
        var saved = current == null
                ? (input.submittedFields() == null ? new JSONObject() : of("provider", "openai"))
                : library.getJSONObject(current);
        var values = input.patch(saved);
        if (current != null && values.get("apiKey") == null && !input.values().containsKey("apiKey"))
            values.put("apiKey", saved.get("apiKey"));
        var errors = new ArrayList<JSONObject>();
        String name = current == null ? str(values.get("name")) : current;
        if (!validConnectionName(name)) {
            errors.add(name == null || name.isEmpty() ? required("/name")
                    : field("/name", "invalid_format", COPY + "errors.connectionNameFormat"));
        } else if (current == null && library.containsKey(name)) {
            errors.add(field("/name", "already_exists", COPY + "errors.connectionNameTaken", "name", name));
        }
        var entry = connectionValues(values, saved.getString("apiKey"), settings, errors);
        if (current != null && errors.isEmpty() && !supportsEmbedding(settings, entry.getString("provider"))
                && settings.getJSONObject("models").values().stream().map(JSONObject.class::cast)
                        .anyMatch(model -> current.equals(model.getString("connection")) && "embedding".equals(model.getString("type")))) {
            errors.add(field("/provider", "invalid_option", COPY + "errors.providerNoEmbeddings"));
        }
        return new Draft(name, entry, errors);
    }

    static JSONObject connectionValues(JSONObject values, String savedKey, JSONObject settings, List<JSONObject> errors) {
        String provider = str(values.get("provider"));
        var providers = settings.getJSONObject("providers");
        var providerFacts = provider == null ? null : providers.getJSONObject(provider);
        if (providerFacts == null) errors.add(invalidOption("/provider"));
        Object base = values.get("apiBase");
        if (base != null && !"".equals(base) && (!(base instanceof String url) || !httpUrl(url))) {
            errors.add(field("/apiBase", "invalid_format", COPY + "errors.invalidUrl"));
        } else if ((base == null || "".equals(base)) && providerFacts != null && providerFacts.getBooleanValue("requiresApiBase")) {
            errors.add(field("/apiBase", "required", COPY + "errors.apiBaseRequired"));
        }
        Object key = values.get("apiKey");
        if ("".equals(key) || !values.containsKey("apiKey")) key = savedKey;
        String literal = str(key);
        if (literal == null || literal.isBlank()) errors.add(field("/apiKey", "required", COPY + "errors.apiKeyRequired"));
        else if (!literalValue(literal)) errors.add(field("/apiKey", "invalid_format", COPY + "errors.literalValueInvalid"));
        else if (literal.stripLeading().startsWith("enc:v1:")) errors.add(field("/apiKey", "invalid_format", COPY + "errors.apiKeyCiphertext"));

        var entry = of("provider", provider, "apiKey", key);
        if (base != null && !"".equals(base)) entry.put("apiBase", base);
        return entry;
    }

    private static boolean httpUrl(String value) {
        if (!value.startsWith("https://") && !value.startsWith("http://")) return false;
        try {
            var url = URI.create(value);
            return url.getRawAuthority() != null && url.getRawUserInfo() == null
                    && !url.getRawAuthority().contains("@") && url.getRawFragment() == null;
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    private static boolean literalValue(String value) {
        var start = value.stripLeading();
        return !start.startsWith("!") && !start.startsWith("$") && !INTERPOLATION.matcher(value).find();
    }

    private static boolean supportsEmbedding(JSONObject settings, String provider) {
        return settings.getJSONObject("providers").getJSONObject(provider).getBooleanValue("supportsEmbeddings");
    }

    static ModelDraft model(Submission input, JSONObject settings, String connection, String current) {
        var models = settings.getJSONObject("models");
        var saved = current == null
                ? (input.submittedFields() == null ? new JSONObject() : of("type", "chat", "responseMode", "stream", "sendDimensions", true))
                : modelForm(current, models.getJSONObject(current), input.submittedFields() == null, supportsVision(settings, current));
        var values = input.patch(saved);
        var errors = new ArrayList<JSONObject>();
        String name = name(values.get("name"));
        if (name == null) errors.add(required("/name"));
        else if (!name.equals(current) && models.containsKey(name)) {
            errors.add(field("/name", "already_exists", COPY + "errors.modelNameTaken", "name", name));
        }
        var draft = of("connection", connection);
        headers(values, draft, errors);
        parameters(values, draft, errors);
        String model = name(values.get("model"));
        if (model == null) errors.add(required("/model"));
        else draft.put("model", model);
        boolean vision = "vision".equals(values.get("type"));
        String type = vision ? "chat" : str(values.get("type"));
        if (type == null || !Set.of("chat", "embedding", "rerank", "transcription").contains(type)) errors.add(invalidOption("/type"));
        draft.put("type", type);
        number(values, draft, errors, "timeoutSeconds", true, 1, null, false);
        number(values, draft, errors, "maxRetries", true, 0, null, false);
        if ("embedding".equals(type)) {
            number(values, draft, errors, "dimensions", true, 1, null, true);
            Object send = values.get("sendDimensions");
            if (send instanceof Boolean) draft.put("sendDimensions", send);
            else if (send != null) errors.add(field("/sendDimensions", "invalid_format", "validation.field.invalidBoolean"));
            var provider = settings.getJSONObject("connections").getJSONObject(connection).getString("provider");
            if (!supportsEmbedding(settings, provider)) {
                errors.add(field("/type", "invalid_option", COPY + "errors.providerNoEmbeddings"));
            }
        } else if ("transcription".equals(type)) {
            var provider = settings.getJSONObject("connections").getJSONObject(connection).getString("provider");
            if (!"openai".equals(provider) && !"custom_openai".equals(provider)) {
                errors.add(field("/type", "invalid_option", COPY + "errors.providerNoTranscription"));
            }
        } else if ("chat".equals(type)) {
            number(values, draft, errors, "contextWindow", true, 1, null, false);
            number(values, draft, errors, "maxOutputTokens", true, 1, null, false);
            number(values, draft, errors, "temperature", false, 0, 2, false);
            number(values, draft, errors, "topP", false, 0, 1, false);
            choice(values, draft, errors, "responseMode", List.of("stream", "complete"));
            var overrides = new JSONObject();
            list(values, overrides, errors, "capabilities", CAPABILITIES);
            list(values, overrides, errors, "reasoningLevels", LEVELS.subList(1, LEVELS.size()));
            Object wire = values.get("reasoningWire");
            if (wire instanceof String ref && !ref.isEmpty() && !DIRECTORY.equals(ref)) overrides.put("reasoningWire", ref);
            else if (wire != null && !DIRECTORY.equals(wire)) errors.add(invalidOption("/reasoningWire"));
            if (!overrides.isEmpty()) draft.put("overrides", overrides);
        }
        return new ModelDraft(name, draft, errors, vision);
    }

    static boolean supportsVision(JSONObject settings, String name) {
        var descriptions = settings.getJSONObject("descriptions");
        var description = descriptions == null ? null : descriptions.getJSONObject(name);
        var capabilities = description == null ? null : description.getJSONArray("capabilities");
        return capabilities != null && capabilities.contains("vision");
    }

    static void requireVision(JSONObject model, JSONObject description) {
        var capabilities = description.getJSONArray("capabilities");
        if (capabilities.contains("vision")) return;
        var overrides = model.getJSONObject("overrides");
        if (overrides == null) {
            overrides = new JSONObject();
            model.put("overrides", overrides);
        }
        var withVision = new ArrayList<>(capabilities);
        withVision.add("vision");
        overrides.put("capabilities", withVision);
    }

    private static JSONObject modelForm(String name, JSONObject model, boolean fullForm, boolean vision) {
        var form = new JSONObject(model);
        form.put("name", name);
        boolean chat = "chat".equals(model.getString("type"));
        if (chat && vision) form.put("type", "vision");
        if (fullForm) {
            if (chat) form.putIfAbsent("responseMode", "stream");
            else form.putIfAbsent("sendDimensions", true);
        }
        var overrides = model.getJSONObject("overrides");
        if (overrides != null) form.putAll(overrides);
        var headers = model.getJSONObject("extraHeaders");
        if (headers != null) form.put("extraHeaders", headers.entrySet().stream()
                .map(header -> of("name", header.getKey(), "value", header.getValue())).toList());
        var parameters = model.getJSONObject("additionalRequestParameters");
        if (parameters != null) form.put("additionalRequestParameters", parameters.toJSONString());
        return form;
    }

    private static void headers(JSONObject values, JSONObject result, List<JSONObject> errors) {
        Object raw = values.get("extraHeaders");
        if (raw == null) return;
        if (!(raw instanceof List<?> rows)) {
            errors.add(field("/extraHeaders", "invalid_array", "validation.field.invalidArray"));
            return;
        }
        var headers = new JSONObject();
        for (int index = 0; index < rows.size(); index++) {
            String path = "/extraHeaders/" + index;
            if (!(rows.get(index) instanceof Map<?, ?> row)) {
                errors.add(field(path, "invalid_object", "validation.field.invalidObject"));
                continue;
            }
            String value = str(row.get("value"));
            String name = str(row.get("name"));
            if (value == null || name == null) {
                errors.add(required(path + (name == null ? "/name" : "/value")));
                continue;
            }
            name = name.strip();
            if (name.isEmpty()) {
                if (!value.isBlank()) errors.add(field(path + "/name", "required", COPY + "errors.headerNameRequired"));
            } else if (headers.containsKey(name)) {
                errors.add(field(path + "/name", "already_exists", COPY + "errors.headerDuplicate", "name", name));
            } else if (!literalValue(value)) {
                errors.add(field(path + "/value", "invalid_format", COPY + "errors.literalValueInvalid"));
            } else {
                headers.put(name, value);
            }
        }
        if (!headers.isEmpty()) result.put("extraHeaders", headers);
    }

    private static void parameters(JSONObject values, JSONObject result, List<JSONObject> errors) {
        String path = "/additionalRequestParameters";
        Object value = values.get("additionalRequestParameters");
        if (value == null || value instanceof String text && text.isBlank()) return;
        if (!(value instanceof String text)) {
            errors.add(field(path, "invalid_format", "validation.field.invalidJson"));
            return;
        }
        Object parsed;
        try {
            parsed = JSON.parse(text);
        } catch (JSONException invalid) {
            errors.add(field(path, "invalid_format", "validation.field.invalidJson"));
            return;
        }
        if (!(parsed instanceof JSONObject object)) errors.add(field(path, "invalid_object", COPY + "errors.jsonObjectExpected"));
        else if (object.containsKey("stream")) errors.add(field(path, "invalid_option", COPY + "errors.streamReserved"));
        else result.put("additionalRequestParameters", object);
    }

    private static void number(JSONObject values, JSONObject result, List<JSONObject> errors, String key,
            boolean integer, int minimum, Integer maximum, boolean required) {
        Object value = values.get(key);
        String path = "/" + key;
        if (value == null) {
            if (required) errors.add(required(path));
        } else if (!(value instanceof Number number)) {
            errors.add(field(path, "invalid_number", "validation.field.invalidNumber"));
        } else if (integer && number.doubleValue() % 1 != 0) {
            errors.add(field(path, "invalid_number", "validation.field.invalidInteger"));
        } else if (number.doubleValue() < minimum) {
            errors.add(minimum == 1 ? field(path, "invalid_number", "validation.field.gtNumber", "min", 0)
                    : field(path, "invalid_number", "validation.field.minNumber", "min", minimum));
        } else if (maximum != null && number.doubleValue() > maximum) {
            errors.add(field(path, "invalid_number", "validation.field.maxNumber", "max", maximum));
        } else {
            result.put(key, value);
        }
    }

    private static void list(JSONObject values, JSONObject result, List<JSONObject> errors, String key,
            java.util.Collection<String> choices) {
        Object value = values.get(key);
        if (value instanceof List<?> items && items.stream().allMatch(item -> item instanceof String && choices.contains(item))) {
            result.put(key, value);
        } else if (value != null) {
            errors.add(invalidOption("/" + key));
        }
    }

    private static void choice(JSONObject values, JSONObject result, List<JSONObject> errors, String key, List<String> choices) {
        Object value = values.get(key);
        if (value == null) return;
        if (choices.contains(value)) result.put(key, value);
        else errors.add(invalidOption("/" + key));
    }

    static void removeDirectoryOverrides(JSONObject model, JSONObject description, List<String> submitted) {
        var overrides = model.getJSONObject("overrides");
        var defaults = of("capabilities", description.get("directoryCapabilities"), "reasoningLevels",
                Objects.requireNonNullElse(description.get("directoryReasoningLevels"), List.of()),
                "reasoningWire", description.getJSONObject("directoryWire") == null ? DIRECTORY
                        : description.getJSONObject("directoryWire").getString("ref"));
        for (String key : OVERRIDES) {
            if (submitted != null && submitted.stream().noneMatch(path -> path.equals("/" + key) || path.startsWith("/" + key + "/"))) {
                continue;
            }
            Object value = overrides.get(key);
            Object baseline = defaults.get(key);
            if (value instanceof List<?> list && baseline instanceof List<?> other
                    ? list.size() == other.size() && list.containsAll(other)
                    : Objects.equals(value, baseline)) overrides.remove(key);
        }
        if (overrides.isEmpty()) model.remove("overrides");
    }

    static String str(Object value) {
        return value instanceof String text ? text : null;
    }

    static String name(Object value) {
        return value instanceof String text && !text.isBlank() ? text.strip() : null;
    }
}
