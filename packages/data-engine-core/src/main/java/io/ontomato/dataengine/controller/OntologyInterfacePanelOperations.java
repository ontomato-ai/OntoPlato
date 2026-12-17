package io.ontomato.dataengine.controller;

import static io.ontomato.dataengine.controller.OntologyInterfacePanelDeclarations.COPY;
import static io.ontomato.dataengine.controller.OntologyInterfacePanelDeclarations.INTERFACE;
import static io.ontomato.dataengine.controller.OntologyInterfacePanelDeclarations.PATH;
import static io.ontomato.dataengine.schedules.ScheduleJson.object;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.schedules.ScheduleJson;
import io.ontomato.dataengine.service.OntologyInterfaceService;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceAttributeCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceAttributeUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceImplementationInput;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipMapping;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceView;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import jakarta.servlet.http.HttpServletRequest;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@Owned
@RestController
@RequestMapping(PATH)
public class OntologyInterfacePanelOperations {
    private static final String ERRORS = "ontologyModel.panelErrors.";

    private final OntologyModelController model;
    private final OntologyInterfaceService interfaces;
    private final ManagementRequestAccess access;
    private final ObjectMapper json;
    private final CoreAssetProductReferences productReferences;

    public OntologyInterfacePanelOperations(OntologyModelController model, OntologyInterfaceService interfaces,
            ManagementRequestAccess access, ObjectMapper json, CoreAssetProductReferences productReferences) {
        this.model = model;
        this.interfaces = interfaces;
        this.access = access;
        this.json = json;
        this.productReferences = productReferences;
    }

    record Target(String kind, String objectType, String primaryKey) {
        boolean draft() { return "draft".equals(kind); }
    }

    record Input(ObjectNode values, List<String> submittedFields) {}

    record Call(Target target, Input input) {}

    record ImpactRequest(List<Call> calls) {}

    record LabelRequest(String id) {}

    record Identity(String objectType, String primaryKey) {}

    record Receipt(Object value, List<Identity> changed,
            @JsonInclude(JsonInclude.Include.NON_NULL) List<Identity> removed,
            @JsonInclude(JsonInclude.Include.NON_NULL) Identity created) {}

    record ImpactObject(Identity target, String label) {}

    record Impact(String summary, long total, List<ImpactObject> objects) {
        Impact(String summary, List<ImpactObject> objects) { this(summary, objects.size(), objects); }
    }

    @PostMapping("/{operation}/write")
    public ObjectNode write(@PathVariable String operation, @RequestBody Call call,
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            HttpServletRequest request) {
        var declared = OntologyInterfacePanelDeclarations.operation(operation);
        validateTarget(declared, call.target());
        var receipt = switch (declared) {
            case SAVE_INTERFACE -> saveInterface(call, lang);
            case SAVE_ATTRIBUTE -> saveAttribute(call, lang);
            case SAVE_RELATIONSHIP -> saveRelationship(call, lang);
            case SAVE_ACTION -> saveAction(call, lang);
            case SAVE_IMPLEMENTATION -> saveImplementation(call, lang);
            case DELETE_INTERFACE -> deleteInterface(call.target().primaryKey(), lang);
            case DELETE_ATTRIBUTE -> deleteAttribute(call.target().primaryKey(), lang);
            case DELETE_RELATIONSHIP -> deleteRelationship(call.target().primaryKey(), lang);
            case DELETE_ACTION -> deleteAction(call.target().primaryKey(), lang);
            case DELETE_IMPLEMENTATION -> deleteImplementation(call.target().primaryKey(), lang);
        };
        return object("kind", "success", "data", receipt);
    }

    @PostMapping("/{operation}/label")
    public ObjectNode label(@PathVariable String operation, @RequestBody LabelRequest body,
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            HttpServletRequest request) {
        var declared = OntologyInterfacePanelDeclarations.operation(operation);
        return object("success", true, "data", object("label", targetLabel(declared, body.id(), lang, request)));
    }

    @PostMapping("/{operation}/impact")
    public ObjectNode impact(@PathVariable String operation, @RequestBody ImpactRequest body,
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            HttpServletRequest request) {
        var declared = OntologyInterfacePanelDeclarations.operation(operation);
        if (body.calls() == null || body.calls().size() != 1) throw invalidRequest();
        var call = body.calls().getFirst();
        validateTarget(declared, call.target());
        User user = access.require(OntologyModelController.Operations.READ);
        if (declared == OntologyInterfacePanelDeclarations.Operation.DELETE_INTERFACE) {
            String name = call.target().primaryKey();
            var view = interfaces.interfaceView(name, user.getDomainId(), lang);
            var references = productReferences.find(user, Asset.INTERFACE, name);
            var summary = text(lang, "panels.ontologyModel.confirmDeleteInterface",
                    Map.of("name", view.displayLabel(), "implementations", view.implementationCount()));
            var assets = List.of(CoreAssetDeleteImpact.object(INTERFACE, name, view.displayLabel()));
            return object("success", true, "data", references.present()
                    ? CoreAssetDeleteImpact.referenced(summary, assets, references, productReferences, lang)
                    : CoreAssetDeleteImpact.impact(summary, assets));
        }
        var key = key(call.target().primaryKey());
        var view = interfaces.interfaceView(key.getFirst(), user.getDomainId(), lang);
        String childLabel = switch (declared) {
            case DELETE_ATTRIBUTE -> interfaces.interfaceAttributes(key.getFirst(), user.getDomainId(), lang).stream()
                    .filter(item -> key.get(1).equals(item.name()))
                    .map(item -> item.showName() == null || item.showName().isBlank() ? item.name() : item.showName())
                    .findFirst().orElse(key.get(1));
            case DELETE_RELATIONSHIP -> key.get(1);
            case DELETE_ACTION -> interfaces.interfaceActions(key.getFirst(), user.getDomainId(), lang)
                    .stream()
                    .filter(item -> key.get(1).equals(item.name()))
                    .map(item -> item.showName() == null || item.showName().isBlank()
                            ? item.name() : item.showName())
                    .findFirst().orElse(key.get(1));
            case DELETE_IMPLEMENTATION -> interfaces.interfaceImplementations(key.getFirst(), user.getDomainId(), lang)
                    .stream()
                    .filter(item -> key.get(1).equals(item.className()))
                    .map(item -> item.classNameLabel() == null || item.classNameLabel().isBlank()
                            ? item.className() : item.classNameLabel())
                    .findFirst().orElse(key.get(1));
            default -> throw invalidRequest();
        };
        var summary = switch (declared) {
            case DELETE_ATTRIBUTE -> text(lang, "panels.confirmation.confirmDeleteInterfaceAttribute",
                    Map.of("interface", view.displayLabel(), "name", childLabel));
            case DELETE_RELATIONSHIP -> text(lang, "panels.confirmation.confirmDeleteInterfaceRelationship",
                    Map.of("interface", view.displayLabel(), "name", childLabel));
            case DELETE_ACTION -> text(lang, "panels.confirmation.confirmDeleteInterfaceAction",
                    Map.of("interface", view.displayLabel(), "name", childLabel));
            case DELETE_IMPLEMENTATION -> text(lang, "panels.confirmation.confirmDeleteInterfaceImplementation",
                    Map.of("interface", view.displayLabel(), "className", childLabel));
            default -> throw invalidRequest();
        };
        var impact = new Impact(summary, List.of(new ImpactObject(interfaceIdentity(key.getFirst()),
                view.displayLabel() + " · " + childLabel)));
        return object("success", true, "data", impact);
    }

    private Receipt saveInterface(Call call, String lang) {
        var input = saveInput(call);
        User user = access.require(OntologyModelController.Operations.CHANGE);
        if (call.target().draft()) {
            var view = interfaces.createInterface(convert(select(input,
                    "name", "showName", "desc", "attributeName", "attributeShowName",
                    "attributeType", "attributeRequired"), InterfaceCreate.class), user, lang);
            var identity = interfaceIdentity(view.name());
            return new Receipt(view, List.of(identity), null, identity);
        }
        String name = call.target().primaryKey();
        var view = interfaces.updateInterface(name, new InterfaceUpdate(
                text(input.values(), "showName"), text(input.values(), "desc")), user, lang);
        return new Receipt(view, List.of(interfaceIdentity(name)), null, null);
    }

    private Receipt saveAttribute(Call call, String lang) {
        var input = saveInput(call);
        User user = access.require(OntologyModelController.Operations.CHANGE);
        if (call.target().draft()) {
            var view = interfaces.createInterfaceAttribute(convert(select(input,
                    "interfaceName", "name", "showName", "type", "required", "attrDesc"),
                    InterfaceAttributeCreate.class), user, lang);
            return new Receipt(view, List.of(interfaceIdentity(view.interfaceName())), null, null);
        }
        var key = key(call.target().primaryKey());
        var view = interfaces.updateInterfaceAttribute(new InterfaceAttributeUpdate(key.getFirst(), key.get(1),
                text(input.values(), "showName"), bool(input.values(), "required"),
                text(input.values(), "attrDesc")), user, lang);
        return new Receipt(view, List.of(interfaceIdentity(view.interfaceName())), null, null);
    }

    private Receipt saveRelationship(Call call, String lang) {
        var input = saveInput(call);
        User user = access.require(OntologyModelController.Operations.CHANGE);
        if (call.target().draft()) {
            var view = interfaces.createInterfaceRelationship(convert(select(input,
                    "interfaceName", "name", "targetKind", "targetName", "direction", "cardinality",
                    "required", "description"), InterfaceRelationshipCreate.class), user, lang);
            return new Receipt(view, List.of(interfaceIdentity(view.interfaceName())), null, null);
        }
        var key = key(call.target().primaryKey());
        var view = interfaces.updateInterfaceRelationship(new InterfaceRelationshipUpdate(key.getFirst(), key.get(1),
                text(input.values(), "cardinality"), bool(input.values(), "required"),
                text(input.values(), "description"), text(input.values(), "direction")), user, lang);
        return new Receipt(view, List.of(interfaceIdentity(view.interfaceName())), null, null);
    }

    private Receipt saveAction(Call call, String lang) {
        var input = saveInput(call);
        User user = access.require(OntologyModelController.Operations.CHANGE);
        var body = convert(select(input,
                "interfaceName", "name", "showName", "required", "description", "parameters"),
                InterfaceActionCreate.class);
        if (call.target().draft()) {
            var view = interfaces.createInterfaceAction(body, user, lang);
            return new Receipt(view, List.of(interfaceIdentity(view.interfaceName())), null, null);
        }
        var key = key(call.target().primaryKey());
        var view = interfaces.updateInterfaceAction(new InterfaceActionUpdate(
                key.getFirst(), key.get(1), body.showName(), body.required(), body.parameters(),
                body.description()), user, lang);
        return new Receipt(view, List.of(interfaceIdentity(view.interfaceName())), null, null);
    }

    private Receipt saveImplementation(Call call, String lang) {
        var input = saveInput(call);
        User user = access.require(OntologyModelController.Operations.CHANGE);
        String interfaceName;
        String className;
        boolean create = call.target().draft();
        if (create) {
            interfaceName = requiredText(input.values(), "interfaceName");
            className = requiredText(input.values(), "className");
        } else {
            var key = key(call.target().primaryKey());
            interfaceName = key.getFirst();
            className = key.get(1);
        }
        var body = implementationInput(input.values(), interfaceName, className);
        var view = create
                ? interfaces.createInterfaceImplementation(body, user, lang)
                : interfaces.updateInterfaceImplementation(body, user, lang);
        return new Receipt(view, List.of(interfaceIdentity(interfaceName)), null, null);
    }

    private Receipt deleteInterface(String name, String lang) {
        User user = access.require(OntologyModelController.Operations.CHANGE);
        interfaces.deleteInterface(name, user, lang);
        var identity = interfaceIdentity(name);
        return new Receipt(Map.of(), List.of(identity), List.of(identity), null);
    }

    private Receipt deleteAttribute(String primaryKey, String lang) {
        var key = key(primaryKey);
        var user = access.require(OntologyModelController.Operations.CHANGE);
        interfaces.deleteInterfaceAttribute(key.getFirst(), key.get(1), user, lang);
        return new Receipt(Map.of(), List.of(interfaceIdentity(key.getFirst())), List.of(), null);
    }

    private Receipt deleteRelationship(String primaryKey, String lang) {
        var key = key(primaryKey);
        var user = access.require(OntologyModelController.Operations.CHANGE);
        interfaces.deleteInterfaceRelationship(key.getFirst(), key.get(1), user, lang);
        return new Receipt(Map.of(), List.of(interfaceIdentity(key.getFirst())), List.of(), null);
    }

    private Receipt deleteAction(String primaryKey, String lang) {
        var key = key(primaryKey);
        var user = access.require(OntologyModelController.Operations.CHANGE);
        interfaces.deleteInterfaceAction(key.getFirst(), key.get(1), user, lang);
        return new Receipt(Map.of(), List.of(interfaceIdentity(key.getFirst())), List.of(), null);
    }

    private Receipt deleteImplementation(String primaryKey, String lang) {
        var key = key(primaryKey);
        var user = access.require(OntologyModelController.Operations.CHANGE);
        interfaces.deleteInterfaceImplementation(key.getFirst(), key.get(1), user, lang);
        return new Receipt(Map.of(), List.of(interfaceIdentity(key.getFirst())), List.of(), null);
    }

    private String targetLabel(OntologyInterfacePanelDeclarations.Operation operation, String id, String lang,
            HttpServletRequest request) {
        try {
            User user = access.require(OntologyModelController.Operations.READ);
            if (operation == OntologyInterfacePanelDeclarations.Operation.DELETE_INTERFACE)
                return interfaces.interfaceView(id, user.getDomainId(), lang).displayLabel();
            var key = key(id);
            String interfaceLabel = interfaces.interfaceView(key.getFirst(), user.getDomainId(), lang).displayLabel();
            String childLabel = switch (operation) {
                case DELETE_ATTRIBUTE -> interfaces.interfaceAttributes(key.getFirst(), user.getDomainId(), lang).stream()
                        .filter(item -> key.get(1).equals(item.name()))
                        .map(item -> item.showName() == null || item.showName().isBlank() ? item.name() : item.showName())
                        .findFirst().orElse(key.get(1));
                case DELETE_IMPLEMENTATION -> interfaces.interfaceImplementations(key.getFirst(), user.getDomainId(), lang)
                        .stream()
                        .filter(item -> key.get(1).equals(item.className()))
                        .map(item -> item.classNameLabel() == null || item.classNameLabel().isBlank()
                                ? item.className() : item.classNameLabel())
                        .findFirst().orElse(key.get(1));
                case DELETE_ACTION -> interfaces.interfaceActions(key.getFirst(), user.getDomainId(), lang).stream()
                        .filter(item -> key.get(1).equals(item.name()))
                        .map(item -> item.showName() == null || item.showName().isBlank()
                                ? item.name() : item.showName())
                        .findFirst().orElse(key.get(1));
                default -> key.get(1);
            };
            return interfaceLabel + " · " + childLabel;
        } catch (RuntimeException unavailable) {
            return id;
        }
    }

    private static void validateTarget(OntologyInterfacePanelDeclarations.Operation operation, Target target) {
        if (target == null) throw invalidRequest();
        if (operation.save && target.draft()) return;
        if ("object".equals(target.kind()) && INTERFACE.equals(target.objectType())
                && target.primaryKey() != null && !target.primaryKey().isBlank()) return;
        throw invalidRequest();
    }

    private InterfaceImplementationInput implementationInput(
            ObjectNode values, String interfaceName, String className) {
        var attributes = new LinkedHashMap<String, String>();
        var relationships = new LinkedHashMap<String, InterfaceRelationshipMapping>();
        var actions = new LinkedHashMap<String, String>();
        values.fields().forEachRemaining(entry -> {
            if (entry.getKey().startsWith("attr__") && entry.getValue().isTextual()) {
                String value = entry.getValue().textValue().trim();
                if (!value.isEmpty()) attributes.put(entry.getKey().substring("attr__".length()), value);
            } else if (entry.getKey().startsWith("rel__") && entry.getValue().isTextual()) {
                String value = entry.getValue().textValue().trim();
                if (!value.isEmpty()) {
                    relationships.put(entry.getKey().substring("rel__".length()),
                            new InterfaceRelationshipMapping(value, ""));
                }
            } else if (entry.getKey().startsWith("act__") && entry.getValue().isTextual()) {
                String value = entry.getValue().textValue().trim();
                if (!value.isEmpty()) actions.put(entry.getKey().substring("act__".length()), value);
            }
        });
        return new InterfaceImplementationInput(interfaceName, className, attributes, relationships, actions);
    }

    private static Input saveInput(Call call) {
        if (call.input() == null || call.input().values() == null) throw invalidRequest();
        return call.input();
    }

    private static ObjectNode select(Input input, String... fields) {
        var result = input.values().objectNode();
        for (String field : fields) {
            if (input.values().has(field)) result.set(field, input.values().get(field));
        }
        return result;
    }

    private <T> T convert(ObjectNode values, Class<T> type) {
        try {
            return json.convertValue(values, type);
        } catch (IllegalArgumentException malformed) {
            throw invalidRequest();
        }
    }

    private static List<String> key(String primaryKey) {
        try {
            var node = ScheduleJson.JSON.readTree(primaryKey);
            if (node != null && node.isArray() && node.size() == 2
                    && node.get(0).isTextual() && node.get(1).isTextual()
                    && !node.get(0).asText().isBlank() && !node.get(1).asText().isBlank()) {
                return List.of(node.get(0).asText().trim(), node.get(1).asText().trim());
            }
        } catch (JsonProcessingException ignored) {
            // invalid request below
        }
        throw invalidRequest();
    }

    private static String requiredText(ObjectNode values, String field) {
        JsonNode value = values.get(field);
        if (value == null || !value.isTextual() || value.asText().isBlank()) throw invalidRequest();
        return value.asText().trim();
    }

    private static String text(ObjectNode values, String field) {
        JsonNode value = values.get(field);
        return value != null && value.isTextual() ? value.asText().trim() : "";
    }

    private static Boolean bool(ObjectNode values, String field) {
        JsonNode value = values.get(field);
        return value != null && value.isBoolean() ? value.booleanValue() : null;
    }

    private static Identity interfaceIdentity(String name) {
        return new Identity(INTERFACE, name);
    }

    private static String text(String lang, String key, Map<String, ?> params) {
        return PanelOperationBundles.format(COPY, lang, key, params);
    }

    private static org.springframework.web.server.ResponseStatusException invalidRequest() {
        return new org.springframework.web.server.ResponseStatusException(
                org.springframework.http.HttpStatus.BAD_REQUEST, "Invalid request");
    }

    @ExceptionHandler({io.ontomato.dataengine.service.OntologyModelException.class,
            io.ontomato.dataengine.service.agent.AgentHttpException.class,
            org.springframework.web.server.ResponseStatusException.class,
            IllegalArgumentException.class,
            org.springframework.http.converter.HttpMessageNotReadableException.class,
            org.springframework.web.bind.ServletRequestBindingException.class})
    public ResponseEntity<JsonNode> failure(Exception error, HttpServletRequest request) {
        var response = model.failure(error);
        var detail = (ObjectNode) response.getBody().get("error");
        String code = detail.get("code").textValue();
        if (error instanceof org.springframework.http.converter.HttpMessageNotReadableException
                || error instanceof org.springframework.web.bind.ServletRequestBindingException
                || error instanceof org.springframework.web.server.ResponseStatusException
                    && ("INVALID_REQUEST".equals(code) || "NOT_FOUND".equals(code))) {
            String lang = request.getHeader(ControllerConst.LANG_HEADER_KEY);
            detail.put("message", text(lang, ERRORS + "invalidRequest", Map.of()));
        }
        if (!request.getRequestURI().endsWith("/write")) return response;
        String message = detail.get("message").textValue();
        if (code.equals("FIELD_VALIDATION_FAILED") || detail.has("fields")) {
            var errors = json.createArrayNode();
            for (var item : detail.path("fields")) {
                ObjectNode field = item.deepCopy();
                field.put("field", item.get("field").textValue().replaceFirst("^/values/", "/"));
                errors.add(field);
            }
            return ResponseEntity.status(response.getStatusCode())
                    .body(object("kind", "refusal", "code", code, "message", message, "errors", errors));
        }
        return ResponseEntity.status(response.getStatusCode()).body(object(
                "kind", response.getStatusCode().is5xxServerError() ? "failure" : "refusal",
                "code", code, "message", message, "details", detail));
    }
}
