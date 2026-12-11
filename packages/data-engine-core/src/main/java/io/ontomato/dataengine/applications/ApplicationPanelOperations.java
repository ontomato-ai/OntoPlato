package io.ontomato.dataengine.applications;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.core.JsonPointer;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonMappingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.applications.ApplicationController.CatalogueFormRequest;
import io.ontomato.dataengine.applications.ApplicationController.CatalogueFormTarget;
import io.ontomato.dataengine.applications.ApplicationController.IdentityUpdate;
import io.ontomato.dataengine.applications.ApplicationController.PanelRegistration;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.service.FormFields;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.ResourceBundle;
import java.util.Set;
import java.util.regex.Pattern;
import org.springframework.web.server.ResponseStatusException;

/** Prepares application operations and commits registrations validated by Workbench. */
public final class ApplicationPanelOperations {
    static final String ROUTE = "/platform/applications/panel-operation";
    static final String INTERNAL_WRITE = "/internal" + ROUTE + "/{operation:save|addEntry|updateEntry|deleteEntry}";
    static final String LABEL = ROUTE + "/{operation:addEntry|updateEntry|deleteEntry|delete}/label";
    private static final String TYPE = "platform:Application";
    private static final String COPY = "panels.productCatalog.";
    private static final String BUNDLE = "application_panel_operations";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final JsonNode SCHEMAS = schemas();
    private static final Pattern POINTER = Pattern.compile("^(?:/(?:[^~/]|~[01])*)+$");
    private static final Set<String> SINGLE_ENTRY_FIELDS = Set.of("id", "pageKey", "panelId", "path", "groupKey", "inputs", "defaultAgent");
    private static final Set<String> ENTRY_FIELDS = Set.of("entry", "panelUses", "framePanelId", "theme", "delivery");

    private ApplicationPanelOperations() {}

    public static List<Declaration> declarations() {
        var labels = new LabelSource(BUNDLE, "");
        var save = operation(TYPE + ".save", "save")
            .fluentPut("kind", "form.save").fluentPut("target", of("source", "draft")).fluentPut("create", true)
            .fluentPut("permission", List.of("domain application creation", "APPLICATION:EDIT"))
            .fluentPut("resultSchema", SCHEMAS.get("savedId"))
            .fluentPut("result", of("fields", List.of("id"), "objectTypes", List.of(TYPE),
                "objects", List.of(of("from", "data.id", "objectType", TYPE)),
                "created", of("from", "data.createdId", "objectType", TYPE, "optional", true)));
        var delete = operation("applications.delete", "delete");
        delete.put("special", of("implementation", "deletePublishedApplication",
            "reason", "Workbench owns the visible panel and projection candidates and builder source. It inspects them as the reader and uses only the confirmed candidates after removing the published application and project."));
        return List.of(save, operation("applications.addEntry", "addEntry"), operation("applications.updateEntry", "updateEntry"),
            operation("applications.deleteEntry", "deleteEntry"), delete)
            .stream().map(operation -> new Declaration(operation, labels)).toList();
    }

    private static JSONObject operation(String id, String name) {
        var op = of("id", id, "objectType", TYPE, "kind", "action", "effect", "write", "batch", false,
            "target", of("source", "input", "input", "application"), "labelKey", COPY + "applicationOperation." + name,
            "permission", "APPLICATION:EDIT", "inputSchema", inputSchema(name), "resultSchema", SCHEMAS.get("delete"),
            "special", of("implementation", "applicationPanelWrite",
                "reason", "Workbench validates panel wiring, entry inputs, default agents, assets, and initial entry candidates locally before committing the prepared application registration to Java."),
            "result", of("objectTypes", List.of(TYPE), "objects", List.of(of("from", "target"))));
        if (!"save".equals(name)) op.put("record", of("path", ROUTE + "/" + name + "/label", "body", "call",
            "httpErrors", "ownerRead", "failureCode", "APPLICATION_NOT_FOUND", "failureKey", COPY + "application.availabilityUnavailable"));
        return op;
    }

    private static JsonNode inputSchema(String name) {
        if (!"updateEntry".equals(name)) return SCHEMAS.get(name);
        ObjectNode schema = SCHEMAS.get("deleteEntry").deepCopy();
        ObjectNode entry = SCHEMAS.at("/addEntry/properties/entry").deepCopy();
        var id = JSON.createObjectNode().put("$ref", "#/properties/entryId");
        var fields = (ObjectNode) entry.get("properties");
        for (var field : List.of("id", "pageKey", "panelId")) fields.set(field, id);
        ((ObjectNode) fields.at("/inputs/additionalProperties/anyOf/0/properties")).set("frameState", id);
        ((ObjectNode) schema.get("properties")).set("entry", entry);
        ((ArrayNode) schema.get("required")).add("entry");
        return schema;
    }

    private static JsonNode schemas() {
        try (var input = ApplicationPanelOperations.class.getResourceAsStream("/application_panel_operation_schemas.json")) {
            return JSON.readTree(input);
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

    private static String text(Locale locale, String key) {
        return ResourceBundle.getBundle(BUNDLE, locale,
            ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES)).getString(key);
    }

    static JSONObject label(ApplicationCatalog catalog, User user, Locale locale, String operation, Call call) {
        var id = selectedId(call.target());
        var record = catalog.catalogueRecord(id, user, locale);
        var appName = Objects.requireNonNullElse(ApplicationCatalog.localizedText(record.getJSONObject("names"), locale), id);
        var input = call.input();
        if (input == null || !input.isObject()) throw ApplicationCatalog.bad("Application operation input is required");
        String entryName = switch (operation) {
            case "addEntry" -> ApplicationCatalog.localizedText(JSON.convertValue(input.path("entry").path("names"), Map.class), locale);
            case "updateEntry", "deleteEntry" -> record.getList("panelUses", ApplicationPanelUse.class).stream()
                .filter(entry -> entry.id().equals(input.path("entryId").asText()))
                .map(entry -> entry.displayName(locale)).filter(Objects::nonNull).findFirst().orElse(null);
            default -> null;
        };
        return of("label", entryName == null ? appName : appName + " / " + entryName);
    }

    record Call(CatalogueFormTarget target, JsonNode input) {}

    record Commit(String applicationId, boolean createOnly, PanelRegistration registration,
                  ApplicationPanelReferences.ValidatedReferences validation) {}

    static JSONObject prepare(ApplicationCatalog catalog, User user, Locale locale, String operation, Call call) {
        try {
            if (call.target() == null || call.input() == null || !call.input().isObject())
                return completed(invalid(locale, "", "invalid_object"));
            return "save".equals(operation) ? save(catalog, user, locale, call) : edit(catalog, user, locale, operation, call);
        } catch (ResponseStatusException refusal) {
            return completed(writeRefusal(refusal));
        } catch (JsonMappingException invalid) {
            var field = invalid.getPath().stream().map(reference -> "/" + (reference.getFieldName() == null
                ? reference.getIndex() : pointerToken(reference.getFieldName()))).reduce("", String::concat);
            int inputs = field.indexOf("/inputs");
            if (inputs >= 0) {
                var message = text(locale, COPY + "applicationOperation.invalidObject");
                return completed(refusal("INVALID_REQUEST", message).fluentPut("errors",
                    List.of(FormFields.error(field.substring(0, inputs + "/inputs".length()), "invalid_object", message))));
            }
            return completed(invalid(locale, field, "invalid_format"));
        } catch (JsonProcessingException invalid) {
            return completed(invalid(locale, "", "invalid_format"));
        }
    }

    static JSONObject commit(ApplicationCatalog catalog, User user, Locale locale, String operation, Commit body) {
        try {
            var id = body.applicationId();
            var opened = catalog.publishValidatedPanelSource(id, body.registration(), user, body.createOnly(), body.validation());
            if (!"save".equals(operation)) return success(of());
            if (!body.createOnly()) return success(of("id", id));
            var result = success(of("id", id, "createdId", id));
            var message = openingAccess(locale, opened.getJSONObject("openingAccess"));
            if (message != null) result.put("message", message);
            return result;
        } catch (ResponseStatusException refusal) {
            return writeRefusal(refusal);
        }
    }

    private static JSONObject writeRefusal(ResponseStatusException error) {
        if (!error.getStatusCode().is4xxClientError()) throw error;
        var code = error.getStatusCode().value() == 403 ? "FORBIDDEN" : "PRODUCT_WRITE_REFUSED";
        return refusal(code, error.getReason());
    }

    private static JSONObject completed(JSONObject receipt) {
        return of("kind", "completed", "receipt", receipt);
    }

    private static JSONObject prepareRegistration(ApplicationCatalog catalog, User user, String id, boolean createOnly,
            ObjectNode registration) throws JsonProcessingException {
        var prepared = catalog.preparePanelSource(id, JSON.treeToValue(registration, PanelRegistration.class), user, createOnly);
        return of("kind", "needsValidation", "applicationId", id, "createOnly", createOnly, "registration", registration,
            "references", prepared.get("references"));
    }

    private static JSONObject save(ApplicationCatalog catalog, User user, Locale locale, Call call) throws JsonProcessingException {
        var target = call.target();
        var input = call.input();
        if (!(input.get("values") instanceof ObjectNode values)) return completed(invalid(locale, "", "invalid_object"));
        var submitted = input.get("submittedFields");
        if (submitted != null) {
            if (!submitted.isArray()) return completed(invalid(locale, "", "invalid_array"));
            for (var pointer : submitted) {
                if (!pointer.isTextual() || !POINTER.matcher(pointer.asText()).matches()) return completed(invalid(locale, "", "invalid_format"));
            }
        }
        boolean draft = "draft".equals(target.kind());
        if (draft || values.has("declaration") && values.has("entry") && values.has("initialOpenEntryIds")) {
            if (!draft) selectedId(target);
            if ((!draft || target.id() == null) && values.hasNonNull("id") && !values.get("id").isTextual())
                return completed(invalid(locale, "", "invalid_format"));
            var id = draft && target.id() != null ? target.id() : values.path("id").textValue();
            if (id == null && values.path("entry").path("path").asText().matches("/applications/app-[a-z0-9-]+"))
                id = values.path("entry").path("path").asText().substring("/applications/".length());
            if (id == null || !id.matches("app-[a-z0-9-]+")) return completed(invalid(locale, "", "invalid_format"));
            if (submitted != null && submitted.isEmpty()) return completed(success(of("id", id)));
            var body = values.deepCopy();
            body.remove("id");
            var badAgents = defaultAgentErrors(body);
            if (!badAgents.isEmpty()) return completed(defaultAgentRefusal(badAgents));
            var pathErrors = new ApplicationCatalogueForm(locale).entriesPathErrors(id, JSON.convertValue(body, JSONObject.class));
            if (!pathErrors.isEmpty()) return completed(fieldRefusal(pathErrors));
            return prepareRegistration(catalog, user, id, true, body);
        }

        var id = selectedId(target);
        boolean singleEntry = !values.has("panelUses") && (values.has("pageKey") && values.has("panelId")
            || submitted != null && containsField(submitted, SINGLE_ENTRY_FIELDS));
        if (submitted != null && submitted.isEmpty() && !(singleEntry && values.path("id").asText().isBlank())) {
            return completed(success(of("id", id)));
        }
        if (singleEntry) {
            var body = current(catalog, user, locale, target, "entries");
            var entries = array(body, "panelUses");
            var index = entryIndex(entries, values.path("id").asText());
            var base = index < 0 ? JSON.createObjectNode().put("id", "").put("pageKey", "").put("panelId", "")
                .put("path", "/applications/" + id + "/") : (ObjectNode) entries.get(index);
            var updated = submitted == null ? values.deepCopy() : merge(base, values, submitted);
            preserveIcon(base, updated);
            if (index < 0) entries.add(updated);
            else entries.set(index, updated);
            var badAgents = defaultAgentErrors(body);
            if (!badAgents.isEmpty()) return completed(defaultAgentRefusal(badAgents));
            var pathErrors = new ApplicationCatalogueForm(locale).singleEntryPathErrors(id, JSON.convertValue(updated, JSONObject.class));
            if (!pathErrors.isEmpty()) return completed(fieldRefusal(pathErrors));
            return prepareRegistration(catalog, user, id, false, body);
        } else {
            boolean entries = submitted == null ? values.has("panelUses") : containsField(submitted, ENTRY_FIELDS);
            var base = submitted == null ? null : current(catalog, user, locale, target, entries ? "entries" : "identity");
            var body = submitted == null ? values : merge(base, values, submitted);
            if (entries) {
                if (base != null && body.get("panelUses") instanceof ArrayNode uses) {
                    var prior = new HashMap<String, JsonNode>();
                    base.get("panelUses").forEach(entry -> prior.put(entry.get("id").asText(), entry));
                    uses.forEach(entry -> {
                        var saved = prior.get(entry.path("id").asText());
                        if (saved != null) preserveIcon(saved, (ObjectNode) entry);
                    });
                }
                var badAgents = defaultAgentErrors(body);
                if (!badAgents.isEmpty()) return completed(defaultAgentRefusal(badAgents));
                var pathErrors = new ApplicationCatalogueForm(locale).entriesPathErrors(id, JSON.convertValue(body, JSONObject.class));
                if (!pathErrors.isEmpty()) return completed(fieldRefusal(pathErrors));
                return prepareRegistration(catalog, user, id, false, body);
            } else {
                var errors = ApplicationCatalogueForm.identityErrors(JSON.convertValue(body, JSONObject.class));
                if (!errors.isEmpty()) return completed(fieldRefusal(errors));
                catalog.updateIdentity(id, JSON.treeToValue(body, IdentityUpdate.class), user);
            }
        }
        return completed(success(of("id", id)));
    }

    private static JSONObject edit(ApplicationCatalog catalog, User user, Locale locale, String operation, Call call)
        throws JsonProcessingException {
        var id = selectedId(call.target());
        if (!"deleteEntry".equals(operation) && !call.input().path("entry").isObject())
            return completed(invalid(locale, "", "invalid_object"));
        if (!"addEntry".equals(operation) && !call.input().path("entryId").isTextual())
            return completed(invalid(locale, "", "invalid_format"));
        if (!"deleteEntry".equals(operation)) {
            var pathErrors = new ApplicationCatalogueForm(locale).entryInputPathErrors(id, JSON.convertValue(call.input().get("entry"), JSONObject.class));
            if (!pathErrors.isEmpty()) return completed(fieldRefusal(pathErrors));
        }
        var body = current(catalog, user, locale, call.target(), "entries");
        var entries = array(body, "panelUses");
        var index = "addEntry".equals(operation) ? -1 : entryIndex(entries, call.input().path("entryId").asText());
        if (!"addEntry".equals(operation) && index < 0)
            return completed(refusal("APPLICATION_ENTRY_UNAVAILABLE", text(locale, COPY + "application.entryUnavailable")));
        switch (operation) {
            case "addEntry" -> entries.add(call.input().get("entry"));
            case "updateEntry" -> entries.set(index, call.input().get("entry"));
            case "deleteEntry" -> entries.remove(index);
            default -> throw new IllegalStateException(operation);
        }
        return prepareRegistration(catalog, user, id, false, body);
    }

    private static String selectedId(CatalogueFormTarget target) {
        if (target == null || !"object".equals(target.kind()) || !TYPE.equals(target.objectType()) || target.primaryKey() == null || target.primaryKey().isEmpty())
            throw ApplicationCatalog.bad("An application object target is required");
        return target.primaryKey();
    }

    private static ObjectNode current(ApplicationCatalog catalog, User user, Locale locale, CatalogueFormTarget target, String section) {
        return JSON.valueToTree(catalog.catalogueForm(new CatalogueFormRequest(section, target, null, null), user, locale).get("values"));
    }

    private static int entryIndex(ArrayNode entries, String id) {
        for (int i = 0; i < entries.size(); i++) if (id.equals(entries.get(i).get("id").asText())) return i;
        return -1;
    }

    private static void preserveIcon(JsonNode base, ObjectNode updated) {
        if (!updated.has("icon") && base.hasNonNull("icon")) updated.set("icon", base.get("icon"));
    }

    private static ArrayNode array(ObjectNode body, String key) {
        return (ArrayNode) body.get(key);
    }

    private static boolean containsField(JsonNode submitted, Set<String> keys) {
        for (var pointer : submitted) if (keys.contains(unescape(pointer.asText().split("/", 3)[1]))) return true;
        return false;
    }

    private static String pointerToken(String key) {
        return key.replace("~", "~0").replace("/", "~1");
    }

    private static String unescape(String token) {
        return token.replace("~1", "/").replace("~0", "~");
    }

    /** A submitted pointer replaces only the branch supplied by the caller, preserving other rows and fields. */
    private static ObjectNode merge(ObjectNode base, ObjectNode values, JsonNode submitted) {
        var merged = base.deepCopy();
        for (var pointer : submitted) {
            var path = pointer.asText();
            var keys = path.substring(1).split("/", -1);
            replace(merged, values, keys, 0, path);
        }
        return merged;
    }

    private static void replace(JsonNode current, JsonNode sent, String[] keys, int depth, String pointer) {
        var key = unescape(keys[depth]);
        var segment = JsonPointer.compile("/" + pointerToken(key));
        var child = sent.at(segment);
        if (child.isMissingNode()) throw ApplicationCatalog.bad("Missing value for submitted field " + pointer);
        var value = child.deepCopy();
        if (depth + 1 < keys.length) {
            var before = current.at(segment);
            if (!before.isMissingNode() && !(before.isObject() && child.isObject() || before.isArray() && child.isArray()))
                throw ApplicationCatalog.bad("Cannot change the parent of submitted field " + pointer);
            value = before.isMissingNode() ? child.isArray() ? JSON.createArrayNode() : JSON.createObjectNode() : before;
            replace(value, child, keys, depth + 1, pointer);
        }
        if (current instanceof ArrayNode rows) {
            var index = segment.getMatchingIndex();
            if (index < 0 || index > rows.size()) throw ApplicationCatalog.bad("Invalid array index in submitted field " + pointer);
            if (index == rows.size()) rows.add(value);
            else rows.set(index, value);
        } else {
            ((ObjectNode) current).set(key, value);
        }
    }

    private static List<ObjectNode> defaultAgentErrors(ObjectNode body) {
        var errors = new ArrayList<ObjectNode>();
        var entries = body.path("panelUses");
        for (int i = 0; i < entries.size(); i++) {
            var agent = entries.path(i).get("defaultAgent");
            if (agent == null || validAgent(agent)) continue;
            var field = "/panelUses/" + i + "/defaultAgent";
            errors.add(FormFields.error(field, "invalid_object", "Field '" + field + "' expects a default agent, received " + agent));
        }
        return errors;
    }

    private static boolean validAgent(JsonNode agent) {
        var key = switch (agent.path("kind").asText()) {
            case "id" -> "id";
            case "preset" -> "agentKind";
            default -> "";
        };
        var value = agent.path(key);
        return agent.size() == 2 && value.isTextual() && !value.asText().isEmpty() && value.asText().length() <= 200;
    }

    private static JSONObject defaultAgentRefusal(List<ObjectNode> errors) {
        return refusal("APPLICATION_ENTRY_INVALID", errors.getFirst().get("message").asText()).fluentPut("errors", errors);
    }

    private static JSONObject fieldRefusal(List<ObjectNode> errors) {
        return refusal("INVALID_REQUEST", errors.getFirst().get("message").asText()).fluentPut("errors", errors);
    }

    private static String openingAccess(Locale locale, JSONObject access) {
        var paragraphs = new ArrayList<String>();
        for (var entry : List.of(Map.entry("granted", "openingGranted"), Map.entry("notGranted", "openingNotGranted"))) {
            var values = access.getList(entry.getKey(), String.class);
            if (!values.isEmpty()) paragraphs.add(text(locale, "panels.appBuilder." + entry.getValue()).replace("{objects}", String.join(", ", values)));
        }
        return paragraphs.isEmpty() ? null : String.join(" ", paragraphs);
    }

    private static JSONObject success(JSONObject data) {
        return of("kind", "success", "data", data);
    }

    private static JSONObject refusal(String code, String message) {
        return of("kind", "refusal", "code", code, "message", message);
    }

    private static JSONObject invalid(Locale locale, String field, String code) {
        var message = text(locale, COPY + "applicationOperation.inputInvalid");
        var reply = refusal("INVALID_REQUEST", message);
        if (!field.isEmpty()) reply.put("errors", List.of(FormFields.error(field, code, message)));
        return reply;
    }
}
