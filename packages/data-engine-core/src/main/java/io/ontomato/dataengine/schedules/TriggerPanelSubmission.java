package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;
import static io.ontomato.dataengine.service.FormFields.error;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.time.DateTimeException;
import java.time.ZoneId;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;

record TriggerPanelSubmission(ObjectNode body, boolean enabled) {
  private static final Set<String> SETTINGS = Set.of("title", "description", "targetKind", "appId", "targetId",
      "executorId", "coauthorIds", "frequency", "timeZone", "notifyEmail", "enabled", "capabilityContent");
  private static final String AGENT_TARGET_KIND = PlatformTasks.AGENT_TARGET_KIND;
  private static final String AGENT_APP_ID = PlatformTasks.AGENT_APP_ID;
  private static final Set<String> TARGETS = Set.of(AGENT_TARGET_KIND, "application", "action", "workflow");
  private static final Set<String> CAPABILITY = Set.of("parameters", "runStartParameters", "inputs", "requester", "goalText");
  private static final String EMAIL_PATTERN =
      "(?i)^(?!\\.)(?!.*\\.\\.)([a-z0-9_'+\\-.]*)[a-z0-9_+-]@([a-z0-9][a-z0-9-]*\\.)+[a-z]{2,}$";

  private static ScheduleException invalidInput(Function<String, String> text, String key) {
    return ScheduleJson.bad(text.apply("platformSchedules.panelInput." + key));
  }

  /** Evaluates panel draft values with the same validation rules used on save. */
  static ArrayNode draftErrors(JsonNode existing, JsonNode rawValues, String changedField, Function<String, String> text) {
    if (rawValues == null || rawValues.isMissingNode() || rawValues.isNull()) return array();
    var fields = new Fields(text);
    if (!rawValues.isObject()) {
      fields.type("", rawValues, "invalid_object", "invalidObject");
      return fields.errors;
    }
    var values = ((ObjectNode) rawValues).deepCopy();
    var settings = values.remove("task");
    if (settings == null) settings = object();
    validateDraft(settings, values, fields);
    if (!fields.errors.isEmpty() || changedField != null) return fields.errors;
    var supplied = (ObjectNode) settings;
    var panelKind = supplied.path("targetKind").asText(existingPanelTargetKind(existing));
    validateBusinessFields(existing, supplied, panelKind, fields);
    return fields.errors;
  }

  static TriggerPanelSubmission prepare(PlatformTasks tasks, JsonNode existing, JsonNode input,
      String locale, Function<String, String> text) {
    var rawValues = input.path("values");
    if (!rawValues.isObject()) throw invalidInput(text, "values");
    var values = existing.isEmpty() ? ((ObjectNode) rawValues).deepCopy() : project(input, text);
    var settings = values.remove("task");
    var fields = new Fields(text);
    if (settings == null) settings = object();
    validateDraft(settings, values, fields);
    fields.requireValid();

    var supplied = (ObjectNode) settings;
    var panelKind = supplied.path("targetKind").asText(existingPanelTargetKind(existing));
    if (!TARGETS.contains(panelKind)) {
      fields.add("/task/targetKind", "invalid_option", "invalidOption");
      fields.requireValid();
    }
    var kind = canonicalTargetKind(panelKind);
    var application = "application".equals(kind);
    var sameKind = kind.equals(existing.path("targetKind").asText());
    var id = targetIdValue(existing, supplied, panelKind, sameKind);
    var storedContent = existing.path("content");
    var timeZone = supplied.path("timeZone");
    if (timeZone.isMissingNode()) timeZone = existing.path("timeZone");
    if (timeZone.isMissingNode()) timeZone = tasks.list(null, null, null, false).get("timeZone");

    var activation = object("kind", kind, "id", id);
    if (application && !id.isEmpty()) {
      var sameApp = sameKind && id.equals(existing.path("appId").asText());
      var parameters = input.has("submittedFields") && sameApp ? ((ObjectNode) storedContent).deepCopy() : object();
      parameters.setAll(values);
      validateContent(parameters, fields);
      fields.requireValid();
      var form = tasks.form(id, object("values", parameters, "changedField", null,
          "taskId", sameApp ? existing.get("id") : null, "timeZone", timeZone), locale);
      var replacement = form.get("values");
      values.fieldNames().forEachRemaining(key -> {
        if (!replacement.has(key)) fields.add("/" + pointer(key), "invalid_object", "invalidOption");
      });
      for (var field : form.get("fields")) {
        var key = field.get("key").textValue();
        if (field.get("required").booleanValue() && replacement.get(key).textValue().isBlank())
          fields.add("/" + pointer(key), "required", "required");
      }
      for (var problem : form.get("errors")) {
        var copy = ((ObjectNode) problem).deepCopy();
        copy.put("field", copy.get("field").textValue().replaceFirst("^/values/", "/"));
        fields.errors.add(copy);
      }
      fields.requireValid();
      activation.set("formRevision", form.get("formRevision"));
      activation.set("values", replacement);
    } else if (!application) {
      var sameTarget = sameKind && id.equals(existing.path("targetId").asText());
      var stored = sameTarget ? storedContent : object();
      var draft = supplied.path("capabilityContent");
      if ("action".equals(kind)) {
        activation.set("parameters", choice(draft, stored, "parameters", object()));
        activation.set("runStartParameters", choice(draft, stored, "runStartParameters", array()));
      } else if ("workflow".equals(kind)) {
        activation.set("inputs", choice(draft, stored, "inputs", object()));
        activation.set("requester", choice(draft, stored, "requester", JSON.getNodeFactory().textNode("")));
        activation.set("goalText", choice(draft, stored, "goalText", JSON.getNodeFactory().textNode("")));
      }
    }

    var validated = validateBusinessFields(existing, supplied, panelKind, fields);
    fields.requireValid();

    var body = object("title", validated.title(),
        "description", choice(supplied, existing, "description", JSON.getNodeFactory().textNode("")),
        "frequency", choice(supplied, existing, "frequency", object("kind", "daily", "time", "09:00")),
        "timeZone", timeZone, "notifyEmail", validated.address().isEmpty() ? null : validated.address(),
        "executorId", choice(supplied, existing, "executorId", JSON.nullNode()),
        "coauthorIds", choice(supplied, existing, "coauthorIds", array()),
        "content", object("source", object("kind", "schedule"), "activation", activation));
    if (input.has("revision")) body.set("revision", input.get("revision"));
    return new TriggerPanelSubmission(body, supplied.path("enabled").asBoolean(true));
  }

  private record ValidatedFields(String title, String address) {}

  private static String existingPanelTargetKind(JsonNode existing) {
    var kind = existing.path("targetKind").asText("");
    if ("application".equals(kind) && AGENT_APP_ID.equals(existing.path("appId").asText())) return AGENT_TARGET_KIND;
    return kind.isEmpty() ? "application" : kind;
  }

  private static String canonicalTargetKind(String panelKind) {
    return AGENT_TARGET_KIND.equals(panelKind) ? "application" : panelKind;
  }

  private static String targetIdValue(JsonNode existing, ObjectNode supplied, String panelKind, boolean sameKind) {
    if (AGENT_TARGET_KIND.equals(panelKind)) return AGENT_APP_ID;
    var idName = "application".equals(panelKind) ? "appId" : "targetId";
    return supplied.path(idName).asText(sameKind ? existing.path(idName).asText("") : "");
  }

  private static ValidatedFields validateBusinessFields(JsonNode existing, ObjectNode supplied, String panelKind, Fields fields) {
    var kind = canonicalTargetKind(panelKind);
    var application = "application".equals(kind);
    var sameKind = kind.equals(existing.path("targetKind").asText());
    var idName = application ? "appId" : "targetId";
    var id = targetIdValue(existing, supplied, panelKind, sameKind);
    var title = supplied.path("title").asText(existing.path("title").asText("")).strip();
    var limit = application ? 200 : 255;
    if (title.isEmpty()) fields.add("/task/title", "required", "required");
    if (title.length() > limit) fields.add("/task/title", "value_too_long", "maxLength", "max", limit);
    if (id.isEmpty()) fields.add("/task/" + idName, "required", "required");
    var email = supplied.has("notifyEmail") ? supplied.path("notifyEmail") : existing.path("notifyEmail");
    var address = email.asText("").strip();
    if (address.length() > 320) fields.add("/task/notifyEmail", "value_too_long", "maxLength", "max", 320);
    else if (!address.isEmpty() && !address.matches(EMAIL_PATTERN))
      fields.add("/task/notifyEmail", "invalid_format", "invalidEmail");
    return new ValidatedFields(title, address);
  }

  private static JsonNode choice(JsonNode supplied, JsonNode stored, String name, JsonNode fallback) {
    if (supplied.has(name)) return supplied.get(name);
    return stored.hasNonNull(name) ? stored.get(name) : fallback;
  }

  /** The form fields use JSON Pointers, including keys containing a slash or tilde. */
  static ObjectNode project(JsonNode input, Function<String, String> text) {
    var values = (ObjectNode) input.get("values");
    if (!input.has("submittedFields")) return values.deepCopy();
    var fields = input.get("submittedFields");
    if (!fields.isArray()) throw invalidInput(text, "submittedFields");
    var selected = new HashSet<String>();
    for (var field : fields) {
      if (!field.isTextual() || !field.textValue().matches("(?:/(?:[^~/]|~[01])*)+"))
        throw invalidInput(text, "submittedField");
      selected.add(field.textValue());
    }
    return pick(values, "", selected);
  }

  private static ObjectNode pick(JsonNode values, String prefix, Set<String> selected, String... descendants) {
    var result = object();
    values.fields().forEachRemaining(field -> {
      var path = prefix + "/" + pointer(field.getKey());
      var value = field.getValue();
      if (selected.contains(path)) result.set(field.getKey(), value);
      else if (prefix.isEmpty() && "task".equals(field.getKey())) {
        result.set("task", value.isObject() ? pick(value, path, selected, "capabilityContent") : value);
      } else if (descendants.length > 0 && descendants[0].equals(field.getKey())) {
        var nested = value.isObject() ? pick(value, path, selected) : value;
        if (!nested.isEmpty() || !nested.isObject()) result.set(field.getKey(), nested);
      }
    });
    return result;
  }

  private static void validateDraft(JsonNode settings, ObjectNode values, Fields fields) {
    if (!settings.isObject()) {
      fields.type("/task", settings, "invalid_object", "invalidObject");
    } else {
      for (var name : new String[]{"title", "description", "appId", "targetId", "timeZone", "notifyEmail", "executorId"}) {
        var value = settings.path(name);
        if (value.isMissingNode() || value.isNull() && Set.of("description", "notifyEmail", "executorId").contains(name))
          continue;
        if (!value.isTextual()) fields.type("/task/" + name, value, "invalid_format", "invalidFormat");
        else if ("executorId".equals(name) && value.textValue().isEmpty()) fields.add("/task/executorId", "required", "required");
        else if ("timeZone".equals(name)) validateTimeZone(value.textValue(), fields);
      }
      if (settings.has("targetKind")) fields.option("/task/targetKind", settings.get("targetKind"), TARGETS);
      if (settings.has("coauthorIds")) fields.ids("/task/coauthorIds", settings.get("coauthorIds"));
      if (settings.has("frequency")) validateFrequency(settings.get("frequency"), fields);
      if (settings.has("enabled") && !settings.get("enabled").isBoolean())
        fields.type("/task/enabled", settings.get("enabled"), "invalid_format", "invalidBoolean");
      if (settings.has("capabilityContent")) validateCapability(settings.get("capabilityContent"), fields);
      if (!SETTINGS.containsAll(fieldNames(settings))) fields.add("/task", "invalid_option", "invalidOption");
    }
    values.fields().forEachRemaining(field -> {
      var path = "/" + pointer(field.getKey());
      if (field.getKey().isEmpty()) fields.add(path, "required", "required");
      else if (!field.getValue().isTextual()) fields.type(path, field.getValue(), "invalid_format", "invalidFormat");
    });
  }

  private static void validateTimeZone(String value, Fields fields) {
    try {
      ZoneId.of(value);
    } catch (DateTimeException exception) {
      fields.add("/task/timeZone", value.isEmpty() ? "required" : "invalid_format", value.isEmpty() ? "required" : "invalidFormat");
    }
  }

  private static void validateCapability(JsonNode value, Fields fields) {
    var path = "/task/capabilityContent";
    if (!value.isObject()) {
      fields.type(path, value, "invalid_object", "invalidObject");
      return;
    }
    for (var key : new String[]{"parameters", "inputs"}) {
      if (value.has(key) && !value.get(key).isObject()) fields.type(path + "/" + key, value.get(key), "invalid_object", "invalidObject");
    }
    if (value.has("runStartParameters")) fields.ids(path + "/runStartParameters", value.get("runStartParameters"));
    for (var key : new String[]{"requester", "goalText"}) {
      if (value.hasNonNull(key) && !value.get(key).isTextual()) fields.add(path + "/" + key, "invalid_format", "invalidFormat");
    }
    if (!CAPABILITY.containsAll(fieldNames(value))) fields.add(path, "invalid_option", "invalidOption");
  }

  private static void validateFrequency(JsonNode value, Fields fields) {
    var path = "/task/frequency";
    if (!value.isObject()) {
      fields.type(path, value, "invalid_object", "invalidObject");
      return;
    }
    for (var variant : TaskDefinition.frequencyValueSchema().get("anyOf")) {
      var properties = variant.get("properties");
      if (!properties.get("kind").get("const").equals(value.get("kind"))) continue;
      properties.fields().forEachRemaining(field -> {
        var key = field.getKey();
        var shape = field.getValue();
        var child = value.path(key);
        var fieldPath = path + "/" + key;
        if (child.isMissingNode() || child.isNull()) fields.add(fieldPath, "required", "required");
        else if (shape.has("enum")) fields.option(fieldPath, child, Set.of("minute", "hour", "day"));
        else if ("integer".equals(shape.path("type").asText()) && !child.canConvertToExactIntegral())
          fields.add(fieldPath, "invalid_number", child.isNumber() ? "invalidInteger" : "invalidNumber");
        else if ("time".equals(key) && (!child.isTextual() || !child.textValue().matches("([01]\\d|2[0-3]):[0-5]\\d")))
          fields.add(fieldPath, "invalid_format", "invalidFormat");
        else if ("expression".equals(key) && (!child.isTextual() || child.textValue().isBlank()))
          fields.add(fieldPath, child.isTextual() ? "required" : "invalid_format", child.isTextual() ? "required" : "invalidFormat");
      });
      if (!fieldNames(properties).containsAll(fieldNames(value))) fields.add(path, "invalid_option", "invalidOption");
      var bound = TaskDefinition.frequencyBound(value);
      if (bound != null) {
        var key = bound.above() ? "platformSchedules.frequency.aboveMaximum" : "platformSchedules.frequency.belowMinimum";
        fields.addMessage(path + "/" + bound.field(), "invalid_format",
            fields.text.apply(key).replace("{limit}", String.valueOf(bound.limit())));
      }
      return;
    }
    fields.add(path + "/kind", "invalid_option", "invalidOption");
  }

  private static void validateContent(ObjectNode values, Fields fields) {
    values.fields().forEachRemaining(field -> {
      if (field.getKey().length() > 256 || field.getValue().textValue().length() > TEXT_MAX)
        fields.add("/" + pointer(field.getKey()), "invalid_format", "invalidFormat");
    });
    if (values.size() > 100 || values.toString().getBytes(StandardCharsets.UTF_8).length > 65536)
      fields.add("/task", "invalid_format", "invalidFormat");
  }

  private static final class Fields {
    private final ArrayNode errors = array();
    private final Function<String, String> text;
    private final Set<String> paths = new HashSet<>();

    Fields(Function<String, String> text) { this.text = text; }

    void add(String field, String code, String rule) {
      addMessage(field, code, text.apply("platformSchedules.validation." + rule));
    }

    void add(String field, String code, String rule, String parameter, int limit) {
      addMessage(field, code,
          text.apply("platformSchedules.validation." + rule).replace("{" + parameter + "}", String.valueOf(limit)));
    }

    void addMessage(String field, String code, String message) {
      if (paths.add(field)) errors.add(error(field, code, message));
    }

    void type(String field, JsonNode value, String code, String rule) {
      if (value.isNull() || value.isMissingNode()) add(field, "required", "required");
      else add(field, code, rule);
    }

    void option(String field, JsonNode value, Set<String> options) {
      if (!value.isTextual()) type(field, value, "invalid_format", "invalidFormat");
      else if (!options.contains(value.textValue())) add(field, "invalid_option", "invalidOption");
    }

    void ids(String field, JsonNode value) {
      if (!value.isArray()) type(field, value, "invalid_array", "invalidArray");
      else for (int i = 0; i < value.size(); i++) {
        var id = value.get(i);
        var path = field + "/" + i;
        if (!id.isTextual()) type(path, id, "invalid_format", "invalidFormat");
        else if (id.textValue().isEmpty()) add(path, "required", "required");
      }
    }

    void requireValid() {
      if (!errors.isEmpty()) throw new ScheduleException(422, "FIELD_VALIDATION_FAILED",
          errors.get(0).get("message").textValue(), Map.of("fields", errors));
    }
  }
}
