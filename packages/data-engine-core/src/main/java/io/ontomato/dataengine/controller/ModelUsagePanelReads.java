package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Collectors;
import org.springframework.stereotype.Component;

@Component
final class ModelUsagePanelReads {
    private static final String MODEL_SETTINGS = "panels.modelSettings.";
    private static final String NO_MODEL = "@none";
    static final List<String> MEDIA_FIELDS = List.of("transcriptionModel", "knowledgeVisionModel");
    private static final List<String> LEVELS = reasoningLevels();

    private final LangService messages;
    private final ChatModelChoices choices;

    ModelUsagePanelReads(LangService messages, ChatModelChoices choices) {
        this.messages = messages;
        this.choices = choices;
    }

    List<Map<String, Object>> connectionUsages(String connection, JSONObject settings, JSONObject agentModels, String language) {
        if (!settings.getJSONObject("connections").containsKey(connection)) {
            throw new OwnerRefusal("NOT_FOUND", "Connection '" + connection + "' not found");
        }
        var models = settings.getJSONObject("models");
        var names = models.keySet().stream()
                .filter(name -> connection.equals(models.getJSONObject(name).getString("connection")))
                .collect(Collectors.toSet());
        var labels = Map.of(
                "where", messages.get(language, MODEL_SETTINGS + "usages.where"),
                "model", messages.get(language, MODEL_SETTINGS + "usages.model"));
        var rows = new ArrayList<Map<String, Object>>();
        String defaultModel = settings.getString("defaultModel");
        if (names.contains(defaultModel)) {
            String label = selectionLabel("/defaultSelection", language);
            rows.add(usage("default:" + defaultModel, label, defaultModel, labels));
        }
        String embeddingModel = settings.getString("embeddingModel");
        if (names.contains(embeddingModel)) {
            String label = selectionLabel("/embeddingModel", language);
            rows.add(usage("embedding:" + embeddingModel, label, embeddingModel, labels));
        }
        for (String field : MEDIA_FIELDS) {
            String model = settings.getString(field);
            if (names.contains(model)) rows.add(usage(field + ":" + model, selectionLabel("/" + field, language), model, labels));
        }
        var agents = agentModels.getJSONArray("agents");
        for (int index = 0; index < agents.size(); index++) {
            var agent = agents.getJSONObject(index);
            String model = agent.getJSONObject("modelSelection").getString("modelId");
            if (names.contains(model)) {
                String kind = agent.getString("kind");
                rows.add(usage("agent:" + agent.getString("id"), agentLabel(kind, language), model, labels));
            }
        }
        return rows;
    }

    private static Map<String, Object> usage(String key, String label, String model, Map<String, String> fieldLabels) {
        return Map.of("primaryKey", key, "label", label, "fields", Map.of("where", label, "model", model),
                "fieldLabels", fieldLabels);
    }

    JSONObject form(JSONObject settings, JSONObject agents, Object drafts, String language) {
        var visibleAgents = agents.getJSONArray("agents").stream().map(JSONObject.class::cast).toList();
        var values = values(settings, visibleAgents, drafts);
        var tasks = values.getJSONObject("taskSelections");
        var defaultSelection = values.getJSONObject("defaultSelection");
        var library = ChatModelChoices.Library.fromSettings(settings, defaultSelection.getString("modelId"),
                defaultSelection.getString("reasoningLevel"));
        String embeddingModel = selectedModel(values.get("embeddingModel"));

        var fields = new ArrayList<JSONObject>();
        var chat = choices.choices(library, false, defaultSelection, language);
        var chatField = field("/defaultSelection", "defaults", selectionLabel("/defaultSelection", language), false, false,
                schema(selectionSchema()), cascade(chat.options()));
        chatField.put("help", text(language, "fields.defaultModelHelp"));
        if (chat.warning() != null) chatField.put("warning", chat.warning());
        else if (library.defaultModel() == null) chatField.put("warning", text(language, "usage.defaultChatUnset"));
        fields.add(chatField);

        var embeddings = new ArrayList<JSONObject>();
        var models = settings.getJSONObject("models");
        for (String name : models.keySet()) {
            var model = models.getJSONObject(name);
            if (!"embedding".equals(model.getString("type"))) continue;
            String dimensions = text(language, "specs.dimensions").replace("{n}", model.getString("dimensions"));
            embeddings.add(option(name, name + " · " + dimensions, model.getString("connection") + " · " + model.getString("model"), null));
        }
        boolean embeddingMissing = embeddingModel != null && embeddings.stream()
                .noneMatch(option -> embeddingModel.equals(option.getString("value")));
        var embeddingOptions = new ArrayList<JSONObject>();
        embeddingOptions.add(option(NO_MODEL, text(language, "usage.noEmbedding"), null, null));
        embeddingOptions.addAll(embeddings);
        if (embeddingMissing) embeddingOptions.add(option(embeddingModel, text(language, "usage.unavailable").replace("{name}", embeddingModel),
                null, text(language, "usage.unavailableReason")));
        var select = JSONObject.of("kind", "select", "options", embeddingOptions, "placeholder", text(language, "usage.noEmbedding"));
        var embeddingField = field("/embeddingModel", "defaults", selectionLabel("/embeddingModel", language), false, false,
                schema(JSONObject.of("type", "string")), select);
        String embeddingHelp = text(language, "fields.embeddingModelHelp");
        if (embeddingModel != null && !embeddingMissing) embeddingHelp += " " + text(language, "fields.embeddingRebuildHint");
        embeddingField.put("help", embeddingHelp);
        if (embeddingMissing) embeddingField.put("warning", missing(embeddingModel, language));
        fields.add(embeddingField);
        for (String key : MEDIA_FIELDS) {
            String selected = selectedModel(values.get(key));
            String unset = text(language, "usage.noMediaModel");
            var options = new ArrayList<JSONObject>();
            options.add(option(NO_MODEL, unset, null, null));
            for (String name : models.keySet()) {
                if (!mediaModelAllowed(settings, key, name)) continue;
                var entry = models.getJSONObject(name);
                options.add(option(name, name, entry.getString("connection") + " · " + entry.getString("model"), null));
            }
            boolean unavailable = selected != null && !mediaModelAllowed(settings, key, selected);
            if (unavailable) options.add(option(selected, text(language, "usage.unavailable").replace("{name}", selected),
                    null, text(language, "usage.unavailableReason")));
            var mediaField = field("/" + key, "defaults", selectionLabel("/" + key, language), false, false,
                    schema(JSONObject.of("type", "string")), JSONObject.of("kind", "select", "options", options, "placeholder", unset));
            mediaField.put("help", text(language, "fields." + key + "Help"));
            if (unavailable) mediaField.put("warning", missing(selected, language));
            fields.add(mediaField);
        }

        var sections = new ArrayList<JSONObject>();
        sections.add(JSONObject.of("key", "defaults", "title", text(language, "usage.sections.defaults")));
        if (!visibleAgents.isEmpty()) {
            sections.add(JSONObject.of("key", "backgroundTasks", "title", text(language, "usage.sections.backgroundTasks"),
                    "hint", text(language, "usage.sections.backgroundTasksHint")));
        }
        for (var agent : visibleAgents) {
            String kind = agent.getString("kind");
            var task = choices.choices(library, true, tasks.getJSONObject(kind), language);
            String path = "/taskSelections/" + kind;
            var taskField = field(path, "backgroundTasks",
                    selectionLabel(path, language), true, false, schema(selectionSchema()), cascade(task.options()));
            taskField.put("defaultValue", JSONObject.of("modelId", null));
            taskField.put("help", text(language, "usage.tasks." + kind + ".help"));
            if (task.warning() != null) taskField.put("warning", task.warning());
            fields.add(taskField);
        }

        return JSONObject.of("sections", sections, "values", values, "fields", fields, "errors", List.of(),
                "save", JSONObject.of("method", "POST", "path", "/api/data-query/model-settings/save", "bodySchema", bodySchema()));
    }

    static JSONObject values(JSONObject settings, List<JSONObject> agents, Object draft) {
        var tasks = new JSONObject();
        for (var agent : agents) tasks.put(agent.getString("kind"), new JSONObject(agent.getJSONObject("modelSelection")));
        if (draft instanceof Map<?, ?> fields) {
            var values = JSONObject.from(fields, JSONWriter.Feature.WriteMapNullValue);
            if (values.containsKey("taskSelections")) {
                if (!(values.get("taskSelections") instanceof Map<?, ?> draftTasks)
                        || draftTasks.values().stream().anyMatch(selection -> !(selection instanceof Map<?, ?>))) {
                    throw new OwnerRefusal("PANEL_READ_OWNER_RESPONSE_INVALID", "Task selections must be an object of model selections");
                }
                tasks.putAll(JSONObject.from(draftTasks, JSONWriter.Feature.WriteMapNullValue));
            }
            if (!(values.get("defaultSelection") instanceof Map<?, ?>)) {
                throw new OwnerRefusal("PANEL_READ_OWNER_RESPONSE_INVALID", "The default selection must be a model selection");
            }
            values.put("taskSelections", tasks);
            return values;
        }
        var defaultSelection = new JSONObject(new LinkedHashMap<>());
        defaultSelection.put("modelId", settings.getString("defaultModel"));
        if (settings.containsKey("defaultReasoningLevel")) defaultSelection.put("reasoningLevel", settings.get("defaultReasoningLevel"));
        return JSONObject.of("defaultSelection", defaultSelection,
                "embeddingModel", Objects.requireNonNullElse(settings.getString("embeddingModel"), NO_MODEL),
                "transcriptionModel", Objects.requireNonNullElse(settings.getString("transcriptionModel"), NO_MODEL),
                "knowledgeVisionModel", Objects.requireNonNullElse(settings.getString("knowledgeVisionModel"), NO_MODEL),
                "taskSelections", tasks);
    }

    static boolean mediaModelAllowed(JSONObject settings, String field, String name) {
        var entry = settings.getJSONObject("models").getJSONObject(name);
        if (entry == null) return false;
        if ("transcriptionModel".equals(field)) return "transcription".equals(entry.getString("type"));
        return "chat".equals(entry.getString("type")) && ModelSettingsPanelValues.supportsVision(settings, name);
    }

    private static String selectedModel(Object value) {
        return value instanceof String text && !text.isEmpty() && !NO_MODEL.equals(text) ? text : null;
    }

    private static JSONObject cascade(List<JSONObject> options) {
        return JSONObject.of("kind", "select", "presentation", "cascade", "options", options);
    }

    private static JSONObject option(String value, String label, String description, String disabledReason) {
        return JSONObject.of("value", value, "label", label, "description", description,
                "disabled", disabledReason != null, "disabledReason", disabledReason);
    }

    private static JSONObject field(String path, String section, String label, boolean required, boolean readOnly,
            JSONObject schema, JSONObject control) {
        return JSONObject.of("path", path, "section", section, "label", label, "required", required, "readOnly", readOnly,
                "refreshOnChange", true, "valueSchema", schema, "control", control);
    }

    /** A fresh schema each time it is used: a shared instance would be written as a JSON reference. */
    private static JSONObject selectionSchema() {
        return JSONObject.of("type", "object", "additionalProperties", false, "required", List.of("modelId"), "properties",
                JSONObject.of("modelId", JSONObject.of("type", List.of("string", "null")),
                        "reasoningLevel", JSONObject.of("type", "string", "enum", LEVELS)));
    }

    static List<String> reasoningLevels() {
        try (var input = ModelUsagePanelReads.class.getResourceAsStream("/ontology-contracts/model-reasoning-levels.json")) {
            return List.copyOf(JSONObject.parseObject(new String(input.readAllBytes(), StandardCharsets.UTF_8)).keySet());
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static JSONObject schema(JSONObject data) {
        data.put("$schema", "http://json-schema.org/draft-07/schema#");
        return data;
    }

    private static JSONObject bodySchema() {
        return schema(JSONObject.of("type", "object", "additionalProperties", false, "properties", JSONObject.of(
                "defaultSelection", selectionSchema(), "embeddingModel", JSONObject.of("type", List.of("string", "null")),
                "transcriptionModel", JSONObject.of("type", List.of("string", "null")),
                "knowledgeVisionModel", JSONObject.of("type", List.of("string", "null")),
                "taskSelections", JSONObject.of("type", "object", "additionalProperties", selectionSchema()))));
    }

    private String missing(String model, String language) {
        return text(language, "usage.missingWarning").replace("{name}", model);
    }

    private String text(String language, String key) {
        return messages.get(language, MODEL_SETTINGS + key);
    }

    String selectionLabel(String path, String language) {
        return switch (path) {
            case "/defaultSelection" -> text(language, "fields.defaultModel");
            case "/embeddingModel" -> text(language, "fields.embeddingModel");
            case "/transcriptionModel", "/knowledgeVisionModel" -> text(language, "fields." + path.substring(1));
            default -> agentLabel(path.substring("/taskSelections/".length()), language);
        };
    }

    String agentLabel(String kind, String language) {
        return messages.get(language, MODEL_SETTINGS + "usage.tasks." + kind + ".label");
    }
}
