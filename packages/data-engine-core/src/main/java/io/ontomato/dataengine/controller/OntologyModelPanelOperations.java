package io.ontomato.dataengine.controller;

import static io.ontomato.dataengine.controller.OntologyModelPanelDeclarations.ATTRIBUTE;
import static io.ontomato.dataengine.controller.OntologyModelPanelDeclarations.COPY;
import static io.ontomato.dataengine.controller.OntologyModelPanelDeclarations.OBJECT_TYPE;
import static io.ontomato.dataengine.controller.OntologyModelPanelDeclarations.PATH;
import static io.ontomato.dataengine.controller.OntologyModelPanelDeclarations.RELATIONSHIP;
import static io.ontomato.dataengine.schedules.ScheduleJson.object;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.JsonPointer;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.OntologyModelService.AttributeView;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeCreate;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeView;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipCreate;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipView;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import jakarta.servlet.http.HttpServletRequest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;
import java.util.stream.Stream;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.ServletRequestBindingException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@Owned
@RestController
@RequestMapping(PATH)
public class OntologyModelPanelOperations {
    private static final String ERRORS = "ontologyModel.panelErrors.";

    private final OntologyModelController model;
    private final ManagementRequestAccess access;
    private final ObjectMapper json;
    private final CoreAssetProductReferences productReferences;

    public OntologyModelPanelOperations(OntologyModelController model, ManagementRequestAccess access, ObjectMapper json,
            CoreAssetProductReferences productReferences) {
        this.model = model;
        this.access = access;
        this.json = json;
        this.productReferences = productReferences;
    }

    record Target(String kind, String objectType, String primaryKey) {
        boolean draft() { return "draft".equals(kind); }
    }

    record Input(ObjectNode values, List<String> submittedFields) {
        boolean submits(String field) {
            return submittedFields == null ? values.has(field) : submittedFields.stream()
                    .map(pointer -> JsonPointer.compile(pointer).getMatchingProperty())
                    .anyMatch(field::equals);
        }

        ObjectNode edited(ObjectNode stored) {
            stored.fieldNames().forEachRemaining(field -> {
                if (submits(field)) stored.set(field, values.get(field));
            });
            return stored;
        }

        ObjectNode select(String... fields) {
            var result = values.objectNode();
            for (String field : fields) {
                if (values.has(field)) result.set(field, values.get(field));
            }
            return result;
        }
    }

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
        var declared = OntologyModelPanelDeclarations.operation(operation);
        validateTarget(declared, call.target());
        var receipt = switch (declared) {
            case SAVE_OBJECT_TYPE -> saveObjectType(call, lang, request);
            case SAVE_ATTRIBUTE -> saveAttribute(call, lang, request);
            case SAVE_RELATIONSHIP -> saveRelationship(call, lang, request);
            case DELETE_OBJECT_TYPE -> deleteObjectType(call.target().primaryKey(), lang);
            case MATERIALIZE_OBJECT_TYPE -> materializeObjectType(call.target().primaryKey(), lang);
            case DELETE_ATTRIBUTE -> deleteAttribute(call.target().primaryKey(), lang);
            case DELETE_RELATIONSHIP -> deleteRelationship(call.target().primaryKey(), lang, request);
            case SET_PRIMARY_KEY -> setPrimaryKey(call.target().primaryKey(), lang);
        };
        return object("kind", "success", "data", receipt);
    }

    @PostMapping("/{operation}/label")
    public ObjectNode label(@PathVariable String operation, @RequestBody LabelRequest body,
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            HttpServletRequest request) {
        return object("success", true, "data", object("label", targetLabel(
                OntologyModelPanelDeclarations.operation(operation), body.id(), lang, request)));
    }

    @PostMapping("/{operation}/impact")
    public ObjectNode impact(@PathVariable String operation, @RequestBody ImpactRequest body,
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            HttpServletRequest request) {
        var declared = OntologyModelPanelDeclarations.operation(operation);
        if (body.calls() == null || body.calls().size() != 1) throw invalidRequest();
        var call = body.calls().getFirst();
        validateTarget(declared, call.target());
        String id = call.target().primaryKey();
        var impact = switch (declared) {
            case DELETE_OBJECT_TYPE -> objectTypeImpact(id, lang, request);
            case MATERIALIZE_OBJECT_TYPE -> {
                var view = readObjectType(id, lang, request);
                yield new Impact(confirmation(lang, "materializeObjectTypeImpact",
                        Map.of("className", view.displayLabel())),
                        List.of(new ImpactObject(objectTypeIdentity(id), view.displayLabel())));
            }
            case DELETE_ATTRIBUTE, DELETE_RELATIONSHIP -> new Impact(
                    confirmation(lang, declared == OntologyModelPanelDeclarations.Operation.DELETE_ATTRIBUTE
                            ? "deleteAttributeImpact" : "deleteRelationshipImpact", Map.of()),
                    List.of(new ImpactObject(new Identity(declared.type, id), targetLabel(declared, id, lang, request))));
            case SAVE_ATTRIBUTE -> saveAttributeImpact(call, lang, request);
            case SET_PRIMARY_KEY -> {
                var key = attributeKey(id);
                var owner = readObjectType(key.className(), lang, request);
                var attributes = readAttributes(key.className(), lang, request);
                var next = attributes.stream().filter(view -> view.name().equals(key.name())).findFirst()
                        .orElseThrow(() -> OntologyModelException.notFound("ATTRIBUTE_NOT_FOUND",
                                text(lang, ERRORS + "attributeNotFound", Map.of())));
                yield primaryKeyImpact(lang, "setPrimaryKeyImpact", owner.displayLabel(), attributeIdentity(next),
                        attributeLabel(next), primaryKeys(attributes, key.name()));
            }
            default -> throw invalidRequest();
        };
        return object("success", true, "data", impact);
    }

    private static void validateTarget(OntologyModelPanelDeclarations.Operation operation, Target target) {
        if (target == null || !(operation.save && target.draft())
                && !("object".equals(target.kind()) && operation.type.equals(target.objectType())
                        && target.primaryKey() != null && !target.primaryKey().isEmpty())) {
            throw invalidRequest();
        }
    }

    private Receipt saveObjectType(Call call, String lang, HttpServletRequest request) {
        var input = saveInput(call);
        var target = call.target();
        var values = input.select("className", "primaryKeyName", "showName", "classDesc",
                "owner", "synonyms", "modelTier", "coreLocked", "capabilityTags", "lifecycleNotes", "designDecisions");
        if (target.draft()) {
            var body = convert(values, ObjectTypeCreate.class);
            access.require(OntologyModelController.Operations.CHANGE);
            var view = model.createObjectType(body, lang).getBody();
            return saved(view, objectTypeIdentity(view.className()), true, List.of());
        }
        String id = target.primaryKey();
        if (input.submittedFields() != null) {
            var current = readObjectType(id, lang, request);
            values = input.edited(object("showName", current.showName(), "classDesc", current.classDesc(),
                    "owner", current.owner(), "synonyms", current.synonyms(), "modelTier", current.modelTier(),
                    "coreLocked", current.coreLocked(), "capabilityTags", current.capabilityTags(),
                    "lifecycleNotes", current.lifecycleNotes(), "designDecisions", current.designDecisions()));
        }
        values.remove("primaryKeyName");
        values.put("className", id);
        var body = convert(values, OntologyModelController.ObjectTypeUpdateRequest.class);
        access.require(OntologyModelController.Operations.CHANGE);
        var view = model.updateObjectType(body, lang);
        return saved(view, objectTypeIdentity(view.className()), false, List.of());
    }

    private Receipt saveAttribute(Call call, String lang, HttpServletRequest request) {
        var input = saveInput(call);
        var target = call.target();
        List<AttributeView> replaced = List.of();
        AttributeView view;
        if (target.draft()) {
            var body = convert(input.select("className", "name", "showName", "type", "attrDesc", "enable",
                    "businessKey", "primaryKey", "options", "owner", "synonyms", "businessValue", "exposureRule",
                    "retirementCondition", "designDecisions"), OntologyModelController.AttributeCreateRequest.class);
            String className = draftPrimaryKeyClass(input);
            if (!className.isEmpty()) replaced = primaryKeys(readAttributes(className, lang, request), null);
            access.require(OntologyModelController.Operations.CHANGE);
            view = model.createAttribute(body, lang).getBody();
        } else {
            var key = attributeKey(target.primaryKey());
            boolean includePrimaryKey = input.submits("primaryKey");
            var values = input.select("showName", "attrDesc", "enable", "businessKey", "primaryKey", "owner",
                    "synonyms", "businessValue", "exposureRule", "retirementCondition", "designDecisions");
            if (input.submittedFields() != null || includePrimaryKey && isTrue(input.values().path("primaryKey"))) {
                var attributes = readAttributes(key.className(), lang, request);
                var current = findAttribute(attributes, key.name());
                if (input.submittedFields() != null) {
                    if (current == null) throw OntologyModelException.notFound("ATTRIBUTE_NOT_FOUND",
                            text(lang, ERRORS + "namedAttributeNotFound", Map.of("name", key.name())));
                    values = input.edited(object("showName", current.showName(), "attrDesc", current.attrDesc(),
                            "enable", current.enable(), "businessKey", current.businessKey(), "primaryKey", current.primaryKey(),
                            "owner", current.owner(), "synonyms", current.synonyms(), "businessValue", current.businessValue(),
                            "exposureRule", current.exposureRule(), "retirementCondition", current.retirementCondition(),
                            "designDecisions", current.designDecisions()));
                }
                if (includePrimaryKey && isTrue(values.path("primaryKey")) && current != null && !current.primaryKey()) {
                    replaced = primaryKeys(attributes, key.name());
                }
            }
            if (!includePrimaryKey) values.remove("primaryKey");
            if (input.submits("options")) {
                var options = input.values().path("options");
                values.set("options", options.isMissingNode() || options.isNull() ? json.createArrayNode() : options);
            }
            values.put("className", key.className()).put("name", key.name());
            var body = convert(values, OntologyModelController.AttributeUpdateRequest.class);
            access.require(OntologyModelController.Operations.CHANGE);
            view = model.updateAttribute(body, lang);
        }
        var related = new ArrayList<Identity>();
        related.add(objectTypeIdentity(view.className()));
        replaced.stream().map(OntologyModelPanelOperations::attributeIdentity).forEach(related::add);
        return saved(view, attributeIdentity(view), target.draft(), related);
    }

    private Receipt saveRelationship(Call call, String lang, HttpServletRequest request) {
        var input = saveInput(call);
        var target = call.target();
        RelationshipView view;
        if (target.draft()) {
            var body = convert(input.select("relationship", "fromclass", "toclass", "desc", "fromField", "toField",
                    "owner", "synonyms", "designDecisions"),
                    RelationshipCreate.class);
            access.require(OntologyModelController.Operations.CHANGE);
            view = model.createRelationship(body, lang).getBody();
        } else {
            String id = target.primaryKey();
            var values = input.select("desc", "fromField", "toField", "owner", "synonyms", "designDecisions");
            if (input.submittedFields() != null) {
                var current = readRelationship(id, lang, request);
                values = input.edited(object("desc", current.desc(), "fromField", current.fromField(), "toField", current.toField(),
                        "owner", current.owner(), "synonyms", current.synonyms(), "designDecisions", current.designDecisions()));
            }
            var body = convert(values.put("relationship", id), OntologyModelController.RelationshipUpdateRequest.class);
            access.require(OntologyModelController.Operations.CHANGE);
            view = model.updateRelationship(body, lang);
        }
        return saved(view, relationshipIdentity(view.relationship()), target.draft(), endpoints(view));
    }

    private Receipt deleteObjectType(String id, String lang) {
        access.require(OntologyModelController.Operations.CHANGE);
        var deleted = model.deleteObjectType(new OntologyModelController.ObjectTypeDeleteRequest(id), lang);
        var removed = new ArrayList<>(List.of(objectTypeIdentity(id)));
        deleted.relationships().stream().map(OntologyModelPanelOperations::relationshipIdentity).forEach(removed::add);
        return new Receipt(deleted, removed, removed, null);
    }

    private Receipt materializeObjectType(String id, String lang) {
        access.require(OntologyModelController.Operations.CHANGE);
        var materialized = model.materializeObjectType(id, lang);
        return new Receipt(materialized, List.of(objectTypeIdentity(id)), null, null);
    }

    private Receipt deleteAttribute(String id, String lang) {
        var key = attributeKey(id);
        access.require(OntologyModelController.Operations.CHANGE);
        model.deleteAttribute(new OntologyModelController.AttributeDeleteRequest(key.className(), key.name()), lang);
        var removed = attributeIdentity(key.className(), key.name());
        return new Receipt(Map.of(), List.of(removed, objectTypeIdentity(key.className())), List.of(removed), null);
    }

    private Receipt deleteRelationship(String id, String lang, HttpServletRequest request) {
        var view = readRelationship(id, lang, request);
        access.require(OntologyModelController.Operations.CHANGE);
        model.deleteRelationship(new OntologyModelController.RelationshipDeleteRequest(id), lang);
        var removed = relationshipIdentity(id);
        return new Receipt(Map.of(), withFirst(removed, endpoints(view)), List.of(removed), null);
    }

    private Receipt setPrimaryKey(String id, String lang) {
        var key = attributeKey(id);
        access.require(OntologyModelController.Operations.CHANGE);
        var attributes = model.setPrimaryKey(new OntologyModelController.PrimaryKeyRequest(key.className(), key.name()), lang);
        var objects = new ArrayList<>(attributes.stream().map(OntologyModelPanelOperations::attributeIdentity).toList());
        objects.add(objectTypeIdentity(key.className()));
        return new Receipt(Map.of("attributes", attributes), objects, null, null);
    }

    private Impact objectTypeImpact(String id, String lang, HttpServletRequest request) {
        access.require(OntologyModelController.Operations.READ);
        var impact = model.deletionImpact(id, lang, request);
        var view = model.objectType(id, lang, request);
        var related = impact.relationships().stream()
                .map(relation -> new ImpactObject(relationshipIdentity(relation.relationship()), relationshipLabel(relation))).toList();
        var objects = withFirst(new ImpactObject(objectTypeIdentity(view.className()), view.displayLabel()), related);
        var references = impact.productReferences();
        if (!references.present()) {
            var summary = confirmation(lang, "deleteObjectTypeImpact",
                    Map.of("attributes", view.attributeCount(), "relationships", related.size()));
            return new Impact(summary, objects);
        }
        var affected = new ArrayList<>(objects);
        var panels = new LinkedHashMap<CoreAssetProductReferences.Product, String>();
        references.panels().forEach(panel -> panels.put(panel, panel.label()));
        references.objectDetails().forEach(panel -> panels.put(panel, productReferences.detailLabel(panel, lang)));
        panels.forEach((panel, label) -> affected.add(new ImpactObject(
                new Identity(CoreAssetDeleteImpact.PANEL, panel.id()), label)));
        references.projections().forEach(projection -> affected.add(
                new ImpactObject(new Identity(CoreAssetDeleteImpact.PROJECTION, projection.id()), projection.label())));
        var summary = confirmation(lang, "deleteObjectTypeReferencedImpact", Map.of())
                + " " + productReferences.guidance(references, lang);
        return new Impact(summary, affected.size() + references.hiddenCount(), affected);
    }

    private Impact saveAttributeImpact(Call call, String lang, HttpServletRequest request) {
        var input = saveInput(call);
        var target = call.target();
        if (target.draft()) {
            String className = draftPrimaryKeyClass(input);
            String name = trimmed(input.values().path("name"));
            if (className.isEmpty() || name.isEmpty()) return null;
            var owner = readObjectType(className, lang, request);
            var replaced = primaryKeys(readAttributes(className, lang, request), null);
            if (replaced.isEmpty()) return null;
            return primaryKeyImpact(lang, "createPrimaryKeyImpact", owner.displayLabel(), attributeIdentity(className, name),
                    visibleLabel(trimmed(input.values().path("showName")), name), replaced);
        }
        if (!input.submits("primaryKey") || !isTrue(input.values().path("primaryKey"))) return null;
        var key = attributeKey(target.primaryKey());
        var owner = readObjectType(key.className(), lang, request);
        var attributes = readAttributes(key.className(), lang, request);
        var current = findAttribute(attributes, key.name());
        if (current == null || current.primaryKey()) return null;
        var replaced = primaryKeys(attributes, key.name());
        if (replaced.isEmpty()) return null;
        return primaryKeyImpact(lang, "setPrimaryKeyImpact", owner.displayLabel(), attributeIdentity(current),
                visibleLabel(trimmed(input.values().path("showName")), attributeLabel(current)), replaced);
    }

    private static Impact primaryKeyImpact(String lang, String summary, String classLabel, Identity target,
            String label, List<AttributeView> replaced) {
        var next = new ImpactObject(target, confirmation(lang, "setPrimaryKeyNewTarget", Map.of("className", classLabel, "attribute", label)));
        var others = replaced.stream().map(view -> new ImpactObject(attributeIdentity(view),
                confirmation(lang, "setPrimaryKeyReplacedTarget", Map.of("className", classLabel, "attribute", attributeLabel(view))))).toList();
        return new Impact(confirmation(lang, summary, Map.of("className", classLabel)), withFirst(next, others));
    }

    private String targetLabel(OntologyModelPanelDeclarations.Operation operation, String id, String lang,
            HttpServletRequest request) {
        return switch (operation) {
            case DELETE_OBJECT_TYPE, MATERIALIZE_OBJECT_TYPE ->
                    ownerLabel(id, () -> readObjectType(id, lang, request).displayLabel());
            case DELETE_RELATIONSHIP -> ownerLabel(id, () -> relationshipLabel(readRelationship(id, lang, request)));
            case DELETE_ATTRIBUTE, SET_PRIMARY_KEY -> {
                var key = attributeKey(id);
                String classLabel = ownerLabel(key.className(), () -> readObjectType(key.className(), lang, request).displayLabel());
                String attributeLabel = ownerLabel(key.name(), () -> {
                    var view = findAttribute(readAttributes(key.className(), lang, request), key.name());
                    return view == null ? key.name() : attributeLabel(view);
                });
                yield classLabel + " · " + attributeLabel;
            }
            default -> throw invalidRequest();
        };
    }

    private static String ownerLabel(String key, Supplier<String> read) {
        try {
            return read.get();
        } catch (OntologyModelException error) {
            if (error.status() == 403 || error.status() == 404) return key;
            throw error;
        } catch (AgentHttpException error) {
            if (error.status() == 403 || error.status() == 404) return key;
            throw error;
        } catch (ResponseStatusException error) {
            if (error.getStatusCode().value() == 403 || error.getStatusCode().value() == 404) return key;
            throw error;
        }
    }

    private ObjectTypeView readObjectType(String id, String lang, HttpServletRequest request) {
        access.require(OntologyModelController.Operations.READ);
        return model.objectType(id, lang, request);
    }

    private List<AttributeView> readAttributes(String id, String lang, HttpServletRequest request) {
        access.require(OntologyModelController.Operations.READ);
        return model.attributes(id, lang, request);
    }

    private RelationshipView readRelationship(String id, String lang, HttpServletRequest request) {
        access.require(OntologyModelController.Operations.READ);
        return model.relationship(id, lang, request);
    }

    private static Input saveInput(Call call) {
        if (call.input() == null || call.input().values() == null) throw invalidRequest();
        return call.input();
    }

    private <T> T convert(ObjectNode values, Class<T> type) {
        try {
            return json.convertValue(values, type);
        } catch (IllegalArgumentException malformedBody) {
            throw invalidRequest();
        }
    }

    private static ResponseStatusException invalidRequest() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid request");
    }

    private static OntologyModelPanelReads.AttributeCenterKey attributeKey(String id) {
        var key = OntologyModelPanelReads.attributeCenterKey(id);
        if (key == null || key.className().isEmpty() || key.name().isEmpty()) throw invalidRequest();
        return key;
    }

    private static AttributeView findAttribute(List<AttributeView> attributes, String name) {
        return attributes.stream().filter(view -> view.name().equals(name)).findFirst().orElse(null);
    }

    private static List<AttributeView> primaryKeys(List<AttributeView> attributes, String except) {
        return attributes.stream().filter(view -> view.primaryKey() && !view.name().equals(except)).toList();
    }

    private static String draftPrimaryKeyClass(Input input) {
        return isTrue(input.values().path("primaryKey")) ? trimmed(input.values().path("className")) : "";
    }

    private static boolean isTrue(JsonNode value) {
        return value.isBoolean() && value.booleanValue();
    }

    private static String trimmed(JsonNode value) {
        return value.isTextual() ? value.textValue().strip() : "";
    }

    private static String attributeLabel(AttributeView view) { return visibleLabel(view.showName(), view.name()); }
    private static String relationshipLabel(RelationshipView view) { return visibleLabel(view.desc(), view.relationship()); }
    private static String visibleLabel(String label, String key) { return label.isEmpty() ? key : label; }

    private static Identity objectTypeIdentity(String name) { return new Identity(OBJECT_TYPE, name); }
    private static Identity relationshipIdentity(String name) { return new Identity(RELATIONSHIP, name); }
    private static Identity attributeIdentity(AttributeView view) { return attributeIdentity(view.className(), view.name()); }
    private static Identity attributeIdentity(String className, String name) {
        return new Identity(ATTRIBUTE, com.alibaba.fastjson2.JSON.toJSONString(List.of(className, name)));
    }

    private static List<Identity> endpoints(RelationshipView view) {
        return Stream.of(view.fromclass(), view.toclass()).distinct()
                .map(OntologyModelPanelOperations::objectTypeIdentity).toList();
    }

    private static <T> List<T> withFirst(T first, List<T> rest) {
        var values = new ArrayList<T>(rest.size() + 1);
        values.add(first);
        values.addAll(rest);
        return values;
    }

    private static Receipt saved(Object view, Identity identity, boolean draft, List<Identity> related) {
        return new Receipt(view, withFirst(identity, related), null, draft ? identity : null);
    }

    private static String confirmation(String lang, String key, Map<String, ?> params) {
        return text(lang, "panels.confirmation." + key, params);
    }

    private static String text(String lang, String key, Map<String, ?> params) {
        return PanelOperationBundles.format(COPY, lang, key, params);
    }

    @ExceptionHandler({OntologyModelException.class, AgentHttpException.class, ResponseStatusException.class,
            IllegalArgumentException.class, HttpMessageNotReadableException.class, ServletRequestBindingException.class})
    public ResponseEntity<JsonNode> failure(Exception error, HttpServletRequest request) {
        var response = model.failure(error);
        var detail = (ObjectNode) response.getBody().get("error");
        String code = detail.get("code").textValue();
        if (error instanceof HttpMessageNotReadableException || error instanceof ServletRequestBindingException
                || (error instanceof ResponseStatusException && ("INVALID_REQUEST".equals(code) || "NOT_FOUND".equals(code)))) {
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
