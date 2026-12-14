package io.ontomato.dataengine.service.sys.panel;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.service.FormFields;
import io.ontomato.dataengine.service.PanelFormFields;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Shared builders for panel records, options, and form descriptions emitted by governance owners. */
final class GovernancePanelFormHelper {
    private GovernancePanelFormHelper() {}

    static JSONObject option(Object value, String label, String description, String disabledReason) {
        String safeLabel = nonBlank(label) != null ? label.trim() : String.valueOf(value);
        JSONObject option = JSONObject.of("value", value, "label", safeLabel);
        option.put("description", description);
        option.put("disabled", disabledReason != null && !disabledReason.isBlank());
        option.put("disabledReason", disabledReason != null && !disabledReason.isBlank() ? disabledReason : null);
        return option;
    }

    static JSONObject option(Object value, String label) {
        return option(value, label, null, null);
    }

    static JSONObject panelOption(String primaryKey, Object value, String label, String description, String unavailableReason) {
        String safeLabel = nonBlank(label) != null ? label.trim() : primaryKey;
        JSONObject option = JSONObject.of("primaryKey", primaryKey, "value", value, "label", safeLabel);
        if (description != null && !description.isBlank()) option.put("description", description);
        if (unavailableReason != null && !unavailableReason.isBlank()) {
            option.put("unavailable", JSONObject.of("reason", unavailableReason));
        }
        return option;
    }

    static JSONObject optionList(JSONArray options, Integer total) {
        JSONObject result = JSONObject.of("options", options);
        if (total != null) result.put("total", total);
        return result;
    }

    static JSONObject textControl(boolean multiline, Integer maxLength) {
        return textControl(multiline, maxLength, null);
    }

    static JSONObject textControl(boolean multiline, Integer maxLength, Integer rows) {
        JSONObject control = JSONObject.of("kind", "text");
        if (multiline) control.put("multiline", true);
        if (maxLength != null && maxLength > 0) control.put("maxLength", maxLength);
        if (rows != null && rows > 0) control.put("rows", rows);
        return control;
    }

    static JSONObject selectControl(JSONArray options, boolean multiple) {
        return selectControl(options, multiple, false);
    }

    static JSONObject selectControl(JSONArray options, boolean multiple, boolean allowCreate) {
        JSONObject control = JSONObject.of("kind", "select", "options", options);
        if (multiple) control.put("multiple", true);
        if (allowCreate) control.put("allowCreate", true);
        return control;
    }

    static JSONObject numberControl() {
        return JSONObject.of("kind", "number");
    }

    static JSONObject numberStepperControl(Integer min) {
        JSONObject control = JSONObject.of("kind", "number", "presentation", "stepper");
        if (min != null) control.put("min", min);
        return control;
    }

    static JSONObject inlineObjectArrayControl(String addLabel, String emptyText, JSONObject defaultItem) {
        JSONObject control = JSONObject.of(
                "kind", "object-array",
                "presentation", "inline",
                "reorderable", false);
        if (nonBlank(addLabel) != null) control.put("addLabel", addLabel);
        if (nonBlank(emptyText) != null) control.put("emptyText", emptyText);
        if (defaultItem != null) control.put("defaultItem", defaultItem);
        return control;
    }

    static JSONObject textField(
            String path,
            String label,
            boolean multiline,
            Integer maxLength,
            Integer rows,
            boolean required,
            boolean readOnly,
            String readOnlyReason,
            String help,
            String section) {
        JSONObject field = PanelFormFields.textField(
                path, label, multiline, null, maxLength, required, readOnly,
                nonBlank(readOnlyReason), nonBlank(help), false);
        if (rows != null && rows > 0) field.getJSONObject("control").put("rows", rows);
        if (nonBlank(section) != null) field.put("section", section);
        return field;
    }

    static JSONObject field(
            String path,
            String label,
            JSONObject control,
            JSONObject valueSchema,
            boolean required,
            boolean readOnly,
            String readOnlyReason,
            String help,
            String warning,
            Object defaultValue,
            String section,
            boolean refreshOnChange) {
        JSONObject field = PanelFormFields.field(
                path, label, control, valueSchema, required, readOnly,
                nonBlank(readOnlyReason), nonBlank(help), refreshOnChange);
        if (nonBlank(warning) != null) field.put("warning", warning);
        if (defaultValue != null) field.put("defaultValue", defaultValue);
        if (nonBlank(section) != null) field.put("section", section);
        return field;
    }

    static JSONObject section(String key, String title, String hint) {
        JSONObject section = JSONObject.of("key", key, "title", title);
        if (nonBlank(hint) != null) section.put("hint", hint);
        return section;
    }

    static JSONObject describe(
            JSONArray fields,
            JSONArray sections,
            JSONObject values,
            List<ObjectNode> errors,
            String savePath,
            JSONObject bodySchema) {
        JSONArray errorArray = new JSONArray();
        if (errors != null) {
            for (ObjectNode error : errors) {
                errorArray.add(JSONObject.parseObject(error.toString()));
            }
        }
        JSONObject description = JSONObject.of(
                "fields", fields,
                "values", values == null ? new JSONObject() : values,
                "errors", errorArray,
                "save", JSONObject.of(
                        "method", "POST",
                        "path", savePath,
                        "bodySchema", bodySchema));
        if (sections != null && !sections.isEmpty()) description.put("sections", sections);
        return description;
    }

    static ObjectNode fieldError(String pointer, String code, String message) {
        return FormFields.error(pointer, code, message);
    }

    static JSONObject ref(String className, String primaryKey, String label) {
        return JSONObject.of(
                "kind", "reference",
                "className", className,
                "primaryKey", primaryKey,
                "label", label == null || label.isBlank() ? primaryKey : label);
    }

    static JSONObject jsonField(Object value) {
        return JSONObject.of("kind", "json", "value", JSON.parse(JSON.toJSONString(value, Feature.WriteMapNullValue)));
    }

    static JSONObject record(
            String primaryKey,
            String className,
            String label,
            String subtitle,
            JSONObject fields,
            Map<String, String> fieldLabels,
            Map<String, String> tones,
            Map<String, List<String>> tags) {
        JSONObject cleanFields = new JSONObject();
        if (fields != null) {
            for (Map.Entry<String, Object> entry : fields.entrySet()) {
                if (entry.getValue() != null) cleanFields.put(entry.getKey(), entry.getValue());
            }
        }
        JSONObject record = JSONObject.of(
                "primaryKey", primaryKey,
                "label", label == null || label.isBlank() ? primaryKey : label,
                "fields", cleanFields);
        if (nonBlank(className) != null) record.put("className", className);
        if (nonBlank(subtitle) != null) record.put("subtitle", subtitle);
        if (fieldLabels != null && !fieldLabels.isEmpty()) record.put("fieldLabels", new LinkedHashMap<>(fieldLabels));
        if (tones != null && !tones.isEmpty()) record.put("tones", new LinkedHashMap<>(tones));
        if (tags != null && !tags.isEmpty()) record.put("tags", new LinkedHashMap<>(tags));
        return record;
    }

    static void putText(JSONObject fields, String key, String value) {
        if (value != null && !value.isBlank()) fields.put(key, value);
    }

    static JSONObject recordQuery(JSONArray rows, long total) {
        return JSONObject.of("rows", rows, "total", Math.max(0L, total));
    }

    static JSONObject applyDraftOrSubmitted(JSONObject saved, JSONObject request, List<String> submittedFields) {
        if (request == null) return saved;
        if (submittedFields != null && !submittedFields.isEmpty()) {
            return PanelFormFields.withSubmitted(saved, request, submittedFields);
        }
        return PanelFormFields.withDraft(saved, request);
    }

    /** The ids on exactly one side: what a replaced relation gained or lost, whose own records change with it. */
    static List<String> changedIds(Collection<String> before, Collection<String> after) {
        Set<String> changed = new LinkedHashSet<>(before);
        changed.addAll(after);
        changed.removeIf(id -> before.contains(id) && after.contains(id));
        return List.copyOf(changed);
    }

    static List<String> stringList(Object value) {
        if (!(value instanceof Collection<?> items)) return List.of();
        return items.stream()
                .filter(String.class::isInstance)
                .map(String.class::cast)
                .map(String::trim)
                .filter(s -> !s.isEmpty())
                .distinct()
                .toList();
    }

    static String nonBlank(String value) {
        return value == null || value.isBlank() ? null : value.trim();
    }

    static String validationMessage(List<ObjectNode> errors, String fallback) {
        if (errors != null && errors.size() == 1) {
            String message = errors.get(0).path("message").asText("");
            if (!message.isBlank()) return message;
        }
        return fallback;
    }

    static String csvSafeCell(String value) {
        String text = value == null ? "" : value;
        if (!text.isEmpty()) {
            char first = text.charAt(0);
            if (first == '=' || first == '+' || first == '-' || first == '@' || first == '\t' || first == '\r') {
                text = "'" + text;
            }
        }
        return csvCell(text);
    }

    static String csvCell(String value) {
        String text = value == null ? "" : value;
        if (text.contains(",") || text.contains("\"") || text.contains("\n") || text.contains("\r")) {
            return "\"" + text.replace("\"", "\"\"") + "\"";
        }
        return text;
    }
}
