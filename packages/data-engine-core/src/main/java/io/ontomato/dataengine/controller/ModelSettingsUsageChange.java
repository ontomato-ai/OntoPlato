package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.controller.ModelSettingsPanelValues.Submission;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;

import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.controller.ModelSettingsPanelOperations.COPY;
import static io.ontomato.dataengine.controller.ModelSettingsPanelValues.*;

record ModelSettingsUsageChange(JSONObject current, JSONObject next, List<Task> tasks, List<JSONObject> errors) {
    record Task(JSONObject agent, JSONObject selection, String path) {}

    static ModelSettingsUsageChange prepare(JSONObject settings, List<JSONObject> agents, Submission input) {
        var current = ModelUsagePanelReads.values(settings, agents, null);
        var values = input.patch(input.submittedFields() == null ? new JSONObject() : current);
        var errors = new ArrayList<JSONObject>();
        var chat = selection(values.get("defaultSelection"), "/defaultSelection", errors);
        String model = chat.getString("modelId");
        String level = chat.getString("reasoningLevel");
        String embedding = name(values.get("embeddingModel"));
        if (NO_MODEL.equals(embedding)) embedding = null;
        if (values.get("embeddingModel") != null && !(values.get("embeddingModel") instanceof String)) {
            errors.add(invalidOption("/embeddingModel"));
        }
        var models = settings.getJSONObject("models");
        if (model != null && !hasType(models, model, "chat"))
            errors.add(field("/defaultSelection", "invalid_option", COPY + "errors.modelReferenceChat"));
        if (embedding != null && !hasType(models, embedding, "embedding"))
            errors.add(field("/embeddingModel", "invalid_option", COPY + "errors.modelReferenceEmbedding"));
        if (model != null && !chat.equals(current.getJSONObject("defaultSelection")) && unsupported(settings, model, level)) {
            errors.add(reasoning("/defaultSelection"));
        }
        var next = settingsWrite(settings);
        next.put("defaultModel", model);
        next.put("embeddingModel", embedding);
        for (String key : ModelUsagePanelReads.MEDIA_FIELDS) {
            if (!values.containsKey(key)) continue;
            Object raw = values.get(key);
            String selected = name(raw);
            if (NO_MODEL.equals(selected)) selected = null;
            if (raw != null && name(raw) == null) {
                errors.add(invalidOption("/" + key));
            } else if (selected != null && !ModelUsagePanelReads.mediaModelAllowed(settings, key, selected)) {
                String reason = "transcriptionModel".equals(key) ? "modelReferenceTranscription" : "modelReferenceVision";
                errors.add(field("/" + key, "invalid_option", COPY + "errors." + reason));
            }
            next.put(key, selected);
        }
        if (model != null && level != null) next.put("defaultReasoningLevel", level);
        else next.remove("defaultReasoningLevel");

        var tasks = new ArrayList<Task>();
        Object rawTasks = values.get("taskSelections");
        if (rawTasks != null && !(rawTasks instanceof Map<?, ?>)) {
            errors.add(field("/taskSelections", "invalid_object", "validation.field.invalidObject"));
        }
        var supplied = rawTasks instanceof Map<?, ?> map ? map : Map.of();
        for (var agent : agents) {
            String kind = agent.getString("kind");
            String path = "/taskSelections/" + kind;
            if (!supplied.containsKey(kind) && !submitted(input, path)) continue;
            var selected = selection(supplied.get(kind), path, errors);
            if (selected.equals(agent.getJSONObject("modelSelection"))) continue;
            String selectedModel = selected.getString("modelId");
            String selectedLevel = selected.getString("reasoningLevel");
            if (selectedModel == null && selectedLevel != null) {
                errors.add(field(path, "invalid_option", COPY + "usage.followLevelUnavailable"));
            } else if (selectedModel != null && !hasType(models, selectedModel, "chat")) {
                errors.add(field(path, "invalid_option", COPY + "usage.missingWarning", "name", selectedModel));
            } else if (selectedModel != null && unsupported(settings, selectedModel, selectedLevel)) {
                errors.add(reasoning(path));
            } else {
                tasks.add(new Task(agent, selected, path));
            }
        }
        return new ModelSettingsUsageChange(current, next, tasks, errors);
    }

    private static boolean submitted(Submission input, String path) {
        return input.submittedFields() != null && input.submittedFields().stream().anyMatch(
                field -> field.equals("/taskSelections") || field.equals(path) || field.startsWith(path + "/"));
    }

    private static JSONObject selection(Object value, String path, List<JSONObject> errors) {
        if (value == null) return of("modelId", null);
        if (!(value instanceof Map<?, ?> selection)) {
            errors.add(field(path, "invalid_object", "validation.field.invalidObject"));
            return of("modelId", null);
        }
        Object raw = selection.get("modelId");
        String name = name(raw);
        if (raw != null && name == null) errors.add(invalidOption(path));
        var result = of("modelId", name);
        if (selection.containsKey("reasoningLevel") && selection.get("reasoningLevel") != null) {
            Object level = selection.get("reasoningLevel");
            if (level instanceof String text && ModelUsagePanelReads.reasoningLevels().contains(text)) {
                result.put("reasoningLevel", level);
            } else {
                errors.add(invalidOption(path));
            }
        }
        return result;
    }

    private static boolean hasType(JSONObject models, String model, String type) {
        var record = models.getJSONObject(model);
        return record != null && type.equals(record.getString("type"));
    }

    private static boolean unsupported(JSONObject settings, String model, String level) {
        if (level == null || "default".equals(level)) return false;
        var descriptions = settings.getJSONObject("descriptions");
        var description = descriptions == null ? null : descriptions.getJSONObject(model);
        return description == null || !description.getJSONArray("levels").contains(level);
    }

    private static JSONObject reasoning(String path) {
        return field(path, "invalid_option", COPY + "usage.reasoningUnavailable");
    }

    boolean defaultsChanged(JSONObject settings) {
        return List.of("defaultModel", "defaultReasoningLevel", "embeddingModel", "transcriptionModel", "knowledgeVisionModel").stream()
                .anyMatch(key -> !Objects.equals(settings.get(key), next.get(key)));
    }

    void acknowledgeDefaults(JSONObject fields, JSONObject saved) {
        var values = ModelUsagePanelReads.values(saved, List.of(), null);
        for (String key : List.of("defaultSelection", "embeddingModel", "transcriptionModel", "knowledgeVisionModel")) {
            if (!Objects.equals(current.get(key), values.get(key))) fields.put("/" + key, values.get(key));
        }
    }
}
