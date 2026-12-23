package io.ontomato.dataengine.service.impl;

import static io.ontomato.dataengine.schedules.ScheduleJson.object;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.schedules.ScheduleJson;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.FormFields;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OntologyInterfaceService;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.OntologyRuleDraft;
import io.ontomato.dataengine.service.OntologyModelService.FormDescription;
import io.ontomato.dataengine.service.OntologyModelService.FormRequest;
import io.ontomato.dataengine.service.OntologyModelService.FormSave;
import io.ontomato.dataengine.service.PanelFormFields;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Service;

@Service
public class OntologyInterfaceServiceImpl implements OntologyInterfaceService {
    private static final Pattern NAME_PATTERN = Pattern.compile("[A-Za-z_][A-Za-z0-9_]*");
    private static final List<String> CARDINALITIES = List.of("one", "many");
    private static final String ATTRIBUTE_PREFIX = "attr__";
    private static final String RELATIONSHIP_PREFIX = "rel__";
    private static final String ACTION_PREFIX = "act__";
    private static final List<String> ACTION_PARAMETER_TYPES = Parameter.TYPES.stream()
            .filter(type -> !Parameter.TYPE_FILE.equals(type))
            .sorted()
            .toList();

    @Autowired
    private AdminService adminService;

    @Autowired
    private LangService langService;

    @Autowired
    private ActionService actionService;

    @Autowired
    @Lazy
    private CoreAssetProductReferences productReferences;

    @Override
    public List<InterfaceView> interfaces(String domainId) {
        var rule = rule(domainId);
        return OntologyInterfaceRegistry.definitions(rule).stream()
                .map(definition -> interfaceView(rule, definition))
                .toList();
    }

    @Override
    public InterfaceView interfaceView(String name, String domainId, String lang) {
        var rule = rule(domainId);
        return interfaceView(rule, requireInterface(rule, name, lang));
    }

    @Override
    public List<InterfaceAttributeView> interfaceAttributes(String interfaceName, String domainId, String lang) {
        var rule = rule(domainId);
        var definition = requireInterface(rule, interfaceName, lang);
        return attributes(definition).stream().map(attribute -> attributeView(interfaceName, attribute)).toList();
    }

    @Override
    public List<InterfaceRelationshipView> interfaceRelationships(String interfaceName, String domainId, String lang) {
        var rule = rule(domainId);
        var definition = requireInterface(rule, interfaceName, lang);
        return relationships(definition).stream().map(relationship -> relationshipView(interfaceName, relationship)).toList();
    }

    @Override
    public List<InterfaceActionView> interfaceActions(String interfaceName, String domainId, String lang) {
        var rule = rule(domainId);
        var definition = requireInterface(rule, interfaceName, lang);
        return actionDefs(definition).stream().map(action -> actionView(interfaceName, action)).toList();
    }

    @Override
    public List<InterfaceImplementationView> interfaceImplementations(String interfaceName, String domainId, String lang) {
        var rule = rule(domainId);
        requireInterface(rule, interfaceName, lang);
        return implementations(rule, interfaceName).stream()
                .map(implementation -> implementationView(rule, interfaceName, implementation))
                .toList();
    }

    @Override
    public InterfaceView createInterface(InterfaceCreate raw, User user, String lang) {
        var rule = rule(user);
        var name = trim(raw.name());
        var showName = trim(raw.showName());
        var attributeName = trim(raw.attributeName());
        var attributeType = normalizeType(raw.attributeType());
        List<ObjectNode> errors = new ArrayList<>();
        required(errors, "name", name, msg(lang, "Admin.interface.nameRequired"));
        required(errors, "showName", showName, msg(lang, "Admin.form.showNameRequired"));
        required(errors, "attributeName", attributeName, msg(lang, "Admin.interface.attributeNameRequired"));
        required(errors, "attributeType", attributeType, msg(lang, "Admin.interface.attributeTypeRequired"));
        if (!name.isEmpty()) validateName(name, "name", errors, lang);
        if (ruleHasType(rule, name)) {
            errors.add(field("name", "already_exists", msg(lang, "Admin.interface.exists").replace("{name}", name)));
        }
        if (!attributeName.isEmpty()) validateName(attributeName, "attributeName", errors, lang);
        if (!attributeType.isEmpty() && !OntologyModelService.ATTRIBUTE_TYPES.contains(attributeType)) {
            errors.add(field("attributeType", "invalid_option", msg(lang, "Admin.interface.attributeTypeInvalid")));
        }
        fail(errors, lang);

        var definition = new LinkedHashMap<String, Object>();
        definition.put("name", name);
        definition.put("showName", showName);
        definition.put("desc", trim(raw.desc()));
        var attr = new LinkedHashMap<String, Object>();
        attr.put("name", attributeName);
        attr.put("showName", trim(raw.attributeShowName()).isEmpty() ? attributeName : trim(raw.attributeShowName()));
        attr.put("type", attributeType);
        attr.put("required", raw.attributeRequired() == null || raw.attributeRequired());
        attr.put("attrDesc", "");
        definition.put("attrs", new ArrayList<>(List.of(attr)));
        definition.put("relationships", new ArrayList<>());
        definition.put("actionDefs", new ArrayList<>());
        interfaceDefinitions(rule).add(definition);
        write(user, rule);
        return interfaceView(rule, definition);
    }

    @Override
    public InterfaceView updateInterface(String name, InterfaceUpdate raw, User user, String lang) {
        var rule = rule(user);
        var definition = requireInterface(rule, name, lang);
        var showName = trim(raw.showName());
        List<ObjectNode> errors = new ArrayList<>();
        required(errors, "showName", showName, msg(lang, "Admin.form.showNameRequired"));
        fail(errors, lang);
        definition.put("showName", showName);
        definition.put("desc", trim(raw.desc()));
        write(user, rule);
        return interfaceView(rule, definition);
    }

    @Override
    public void deleteInterface(String name, User user, String lang) {
        var rule = rule(user);
        var definition = requireInterface(rule, name, lang);
        var references = productReferences.find(user, Asset.INTERFACE, name);
        if (references.present()) {
            throw OntologyModelException.conflict("INTERFACE_IN_USE",
                    productReferences.refusal(references, Asset.INTERFACE, lang, false), references.details());
        }
        var referencing = OntologyInterfaceRegistry.definitions(rule).stream()
                .filter(other -> !name.equals(other.get("name")))
                .filter(other -> relationships(other).stream().anyMatch(relationship -> {
                    var target = relationship.get("target");
                    return target instanceof Map<?, ?> map
                            && "interface".equals(map.get("kind"))
                            && name.equals(map.get("name"));
                }))
                .map(other -> Objects.toString(other.get("name"), ""))
                .filter(value -> !value.isEmpty())
                .toList();
        if (!referencing.isEmpty()) {
            throw OntologyModelException.conflict("INTERFACE_IN_USE",
                    msg(lang, "Admin.interface.referencedBy").replace("{names}", String.join(", ", referencing)),
                    Map.of("interfaces", referencing));
        }
        interfaceDefinitions(rule).remove(definition);
        implementationDefinitions(rule).removeIf(item -> name.equals(trim(item.get("interface"))));
        write(user, rule);
    }

    @Override
    public InterfaceAttributeView createInterfaceAttribute(InterfaceAttributeCreate raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var definition = requireInterface(rule, interfaceName, lang);
        var name = trim(raw.name());
        var type = normalizeType(raw.type());
        var showName = trim(raw.showName());
        List<ObjectNode> errors = new ArrayList<>();
        required(errors, "interfaceName", interfaceName, msg(lang, "Admin.interface.nameRequired"));
        required(errors, "name", name, msg(lang, "Admin.interface.attributeNameRequired"));
        required(errors, "type", type, msg(lang, "Admin.interface.attributeTypeRequired"));
        required(errors, "showName", showName, msg(lang, "Admin.form.showNameRequired"));
        if (!name.isEmpty()) validateName(name, "name", errors, lang);
        if (attributes(definition).stream().anyMatch(attr -> name.equals(trim(attr.get("name"))))) {
            errors.add(field("name", "already_exists", msg(lang, "Admin.interface.attributeExists")));
        }
        if (!type.isEmpty() && !OntologyModelService.ATTRIBUTE_TYPES.contains(type)) {
            errors.add(field("type", "invalid_option", msg(lang, "Admin.interface.attributeTypeInvalid")));
        }
        boolean isRequired = Boolean.TRUE.equals(raw.required());
        if (isRequired) ensureRequiredMappingCanBeAdded(rule, interfaceName, errors, lang);
        fail(errors, lang);

        var attr = new LinkedHashMap<String, Object>();
        attr.put("name", name);
        attr.put("showName", showName);
        attr.put("type", type);
        attr.put("required", isRequired);
        attr.put("attrDesc", trim(raw.attrDesc()));
        attributes(definition).add(attr);
        write(user, rule);
        return attributeView(interfaceName, attr);
    }

    @Override
    public InterfaceAttributeView updateInterfaceAttribute(InterfaceAttributeUpdate raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var definition = requireInterface(rule, interfaceName, lang);
        var attribute = requireAttribute(definition, trim(raw.name()), lang);
        var showName = trim(raw.showName());
        List<ObjectNode> errors = new ArrayList<>();
        required(errors, "showName", showName, msg(lang, "Admin.form.showNameRequired"));
        if (Boolean.TRUE.equals(raw.required()) && !Boolean.TRUE.equals(attribute.get("required"))) {
            ensureRequiredMappingCanBeAdded(rule, interfaceName, errors, lang);
        }
        fail(errors, lang);
        attribute.put("showName", showName);
        attribute.put("required", Boolean.TRUE.equals(raw.required()));
        attribute.put("attrDesc", trim(raw.attrDesc()));
        write(user, rule);
        return attributeView(interfaceName, attribute);
    }

    @Override
    public void deleteInterfaceAttribute(String interfaceName, String name, User user, String lang) {
        var rule = rule(user);
        var owner = trim(interfaceName);
        var attributeName = trim(name);
        var definition = requireInterface(rule, owner, lang);
        if (attributes(definition).size() <= 1) {
            throw validation(lang, "name", "Interface requires at least one attribute",
                    msg(lang, "Admin.interface.lastAttribute"));
        }
        var attribute = requireAttribute(definition, attributeName, lang);
        attributes(definition).remove(attribute);
        for (var implementation : implementations(rule, owner)) {
            var mappings = map(implementation.get("attributes"));
            if (mappings != null) mappings.remove(attributeName);
        }
        write(user, rule);
    }

    @Override
    public InterfaceRelationshipView createInterfaceRelationship(InterfaceRelationshipCreate raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var definition = requireInterface(rule, interfaceName, lang);
        var name = trim(raw.name());
        var targetKind = trim(raw.targetKind());
        var targetName = trim(raw.targetName());
        String direction = OntologyInterfaceRegistry.normalizeRelationshipDirection(raw.direction());
        var cardinality = trim(raw.cardinality());
        List<ObjectNode> errors = new ArrayList<>();
        required(errors, "name", name, msg(lang, "Admin.interface.relationshipNameRequired"));
        required(errors, "targetKind", targetKind, msg(lang, "Admin.interface.targetRequired"));
        required(errors, "targetName", targetName, msg(lang, "Admin.interface.targetRequired"));
        if (direction == null) {
            errors.add(field("direction", "invalid_option", msg(lang, "Admin.interface.directionInvalid")));
        }
        required(errors, "cardinality", cardinality, msg(lang, "Admin.interface.cardinalityRequired"));
        if (!name.isEmpty()) validateName(name, "name", errors, lang);
        if (relationships(definition).stream().anyMatch(item -> name.equals(trim(item.get("name"))))) {
            errors.add(field("name", "already_exists", msg(lang, "Admin.interface.relationshipExists")));
        }
        if (!Set.of("class", "interface").contains(targetKind)) {
            errors.add(field("targetKind", "invalid_option", msg(lang, "Admin.interface.targetKindInvalid")));
        }
        if (!CARDINALITIES.contains(cardinality)) {
            errors.add(field("cardinality", "invalid_option", msg(lang, "Admin.interface.cardinalityInvalid")));
        }
        if ("class".equals(targetKind) && findClass(rule, targetName) == null) {
            errors.add(field("targetName", "not_found", msg(lang, "Admin.interface.targetMissing")));
        }
        if ("interface".equals(targetKind) && OntologyInterfaceRegistry.definition(rule, targetName) == null) {
            errors.add(field("targetName", "not_found", msg(lang, "Admin.interface.targetMissing")));
        }
        boolean isRequired = Boolean.TRUE.equals(raw.required());
        if (isRequired) ensureRequiredMappingCanBeAdded(rule, interfaceName, errors, lang);
        fail(errors, lang);

        var relationship = new LinkedHashMap<String, Object>();
        relationship.put("name", name);
        relationship.put("target", new LinkedHashMap<>(Map.of("kind", targetKind, "name", targetName)));
        relationship.put("direction", direction);
        relationship.put("cardinality", cardinality);
        relationship.put("required", isRequired);
        relationship.put("description", trim(raw.description()));
        relationships(definition).add(relationship);
        write(user, rule);
        return relationshipView(interfaceName, relationship);
    }

    @Override
    public InterfaceRelationshipView updateInterfaceRelationship(InterfaceRelationshipUpdate raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var definition = requireInterface(rule, interfaceName, lang);
        var relationship = requireRelationship(definition, trim(raw.name()), lang);
        var cardinality = trim(raw.cardinality());
        String existingDirection = OntologyInterfaceRegistry.relationshipDirection(relationship);
        String direction = trim(raw.direction()).isEmpty()
                ? existingDirection : OntologyInterfaceRegistry.normalizeRelationshipDirection(raw.direction());
        List<ObjectNode> errors = new ArrayList<>();
        if (direction == null) {
            errors.add(field("direction", "invalid_option", msg(lang, "Admin.interface.directionInvalid")));
        } else if (!direction.equals(existingDirection)
                && implementations(rule, interfaceName).stream()
                        .anyMatch(implementation -> OntologyInterfaceRegistry.relationshipMapping(
                                implementation, trim(relationship.get("name"))) != null)) {
            errors.add(field("direction", "invalid_option",
                    msg(lang, "Admin.interface.relationshipDirectionInUse")));
        }
        if (!CARDINALITIES.contains(cardinality)) {
            errors.add(field("cardinality", "invalid_option", msg(lang, "Admin.interface.cardinalityInvalid")));
        }
        if (Boolean.TRUE.equals(raw.required()) && !Boolean.TRUE.equals(relationship.get("required"))) {
            ensureRequiredMappingCanBeAdded(rule, interfaceName, errors, lang);
        }
        fail(errors, lang);
        relationship.put("direction", direction);
        relationship.put("cardinality", cardinality);
        relationship.put("required", Boolean.TRUE.equals(raw.required()));
        relationship.put("description", trim(raw.description()));
        write(user, rule);
        return relationshipView(interfaceName, relationship);
    }

    @Override
    public void deleteInterfaceRelationship(String interfaceName, String name, User user, String lang) {
        var rule = rule(user);
        var owner = trim(interfaceName);
        var relationshipName = trim(name);
        var definition = requireInterface(rule, owner, lang);
        var relationship = requireRelationship(definition, relationshipName, lang);
        relationships(definition).remove(relationship);
        for (var implementation : implementations(rule, owner)) {
            var mappings = map(implementation.get("relationships"));
            if (mappings != null) mappings.remove(relationshipName);
        }
        write(user, rule);
    }

    @Override
    public InterfaceActionView createInterfaceAction(InterfaceActionCreate raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var definition = requireInterface(rule, interfaceName, lang);
        var name = trim(raw.name());
        var showName = trim(raw.showName());
        List<ObjectNode> errors = new ArrayList<>();
        required(errors, "interfaceName", interfaceName, msg(lang, "Admin.interface.nameRequired"));
        required(errors, "name", name, msg(lang, "Admin.interface.actionNameRequired"));
        if (!name.isEmpty()) validateName(name, "name", errors, lang);
        if (OntologyInterfaceRegistry.actionDef(definition, name) != null) {
            errors.add(field("name", "already_exists", msg(lang, "Admin.interface.actionExists")));
        }
        var parameters = normalizeActionParameters(raw.parameters(), errors, lang);
        if (Boolean.TRUE.equals(raw.required())) {
            ensureActionRequiredMappings(rule, interfaceName, name, errors, lang);
        }
        fail(errors, lang);
        var action = new LinkedHashMap<String, Object>();
        action.put("name", name);
        action.put("showName", showName.isEmpty() ? name : showName);
        action.put("required", Boolean.TRUE.equals(raw.required()));
        action.put("description", trim(raw.description()));
        action.put("parameters", parameters);
        actionDefs(definition).add(action);
        write(user, rule);
        return actionView(interfaceName, action);
    }

    @Override
    public InterfaceActionView updateInterfaceAction(InterfaceActionUpdate raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var definition = requireInterface(rule, interfaceName, lang);
        var action = requireAction(definition, trim(raw.name()), lang);
        var showName = trim(raw.showName());
        List<ObjectNode> errors = new ArrayList<>();
        var parameters = normalizeActionParameters(raw.parameters(), errors, lang);
        boolean wasRequired = Boolean.TRUE.equals(action.get("required"));
        boolean isRequired = Boolean.TRUE.equals(raw.required());
        if (isRequired && !wasRequired) {
            ensureActionRequiredMappings(rule, interfaceName, trim(action.get("name")), errors, lang);
        }
        fail(errors, lang);
        var candidate = new LinkedHashMap<>(action);
        candidate.put("showName", showName.isEmpty() ? trim(action.get("name")) : showName);
        candidate.put("required", Boolean.TRUE.equals(raw.required()));
        candidate.put("description", trim(raw.description()));
        candidate.put("parameters", parameters);
        validateActionDefinitionChange(rule, definition, candidate, user.getDomainId(), lang);
        action.clear();
        action.putAll(candidate);
        write(user, rule);
        return actionView(interfaceName, action);
    }

    @Override
    public void deleteInterfaceAction(String interfaceName, String name, User user, String lang) {
        var rule = rule(user);
        var owner = trim(interfaceName);
        var actionName = trim(name);
        var definition = requireInterface(rule, owner, lang);
        var action = requireAction(definition, actionName, lang);
        actionDefs(definition).remove(action);
        for (var implementation : implementations(rule, owner)) {
            var mappings = map(implementation.get(OntologyInterfaceRegistry.ACTION_MAPPINGS));
            if (mappings != null) mappings.remove(actionName);
        }
        write(user, rule);
    }

    @Override
    public InterfaceImplementationView createInterfaceImplementation(
            InterfaceImplementationInput raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var className = trim(raw.className());
        var definition = requireInterface(rule, interfaceName, lang);
        List<ObjectNode> errors = new ArrayList<>();
        required(errors, "interfaceName", interfaceName, msg(lang, "Admin.interface.nameRequired"));
        required(errors, "className", className, msg(lang, "Admin.interface.classNameRequired"));
        var classDef = findClass(rule, className);
        if (!className.isEmpty() && classDef == null) {
            errors.add(field("className", "not_found", msg(lang, "Admin.interface.classMissing")));
        }
        if (OntologyInterfaceRegistry.implementation(rule, interfaceName, className) != null) {
            errors.add(field("className", "already_exists", msg(lang, "Admin.interface.implementationExists")));
        }
        validateMappings(rule, definition, className, classDef, raw, errors, lang, user.getDomainId());
        fail(errors, lang);
        var implementation = implementationMap(rule, definition, raw, className);
        implementationDefinitions(rule).add(implementation);
        write(user, rule);
        return implementationView(rule, interfaceName, implementation);
    }

    @Override
    public InterfaceImplementationView updateInterfaceImplementation(
            InterfaceImplementationInput raw, User user, String lang) {
        var rule = rule(user);
        var interfaceName = trim(raw.interfaceName());
        var className = trim(raw.className());
        var definition = requireInterface(rule, interfaceName, lang);
        var implementation = OntologyInterfaceRegistry.implementation(rule, interfaceName, className);
        List<ObjectNode> errors = new ArrayList<>();
        if (implementation == null) {
            errors.add(field("className", "not_found", msg(lang, "Admin.interface.implementationMissing")));
        }
        var classDef = findClass(rule, className);
        validateMappings(rule, definition, className, classDef, raw, errors, lang, user.getDomainId());
        fail(errors, lang);
        implementation.put("attributes", new LinkedHashMap<>(nullSafe(raw.attributes())));
        implementation.put("relationships", relationshipMaps(rule, definition, raw.relationships()));
        implementation.put("actions", actionMaps(raw.actions()));
        write(user, rule);
        return implementationView(rule, interfaceName, implementation);
    }

    @Override
    public void deleteInterfaceImplementation(String interfaceName, String className, User user, String lang) {
        var rule = rule(user);
        var owner = trim(interfaceName);
        var name = trim(className);
        requireInterface(rule, owner, lang);
        if (!implementationDefinitions(rule).removeIf(item ->
                owner.equals(trim(item.get("interface"))) && name.equals(trim(item.get("className"))))) {
            throw OntologyModelException.notFound("INTERFACE_IMPLEMENTATION_NOT_FOUND",
                    msg(lang, "Admin.interface.implementationMissing"));
        }
        write(user, rule);
    }

    @Override
    public FormDescription interfaceForm(FormRequest body, String domainId, String lang) {
        var rule = rule(domainId);
        boolean edit = "object".equals(body.target() == null ? null : body.target().kind());
        var rawValues = body.values() == null ? Map.<String, Object>of() : body.values();
        if (edit) {
            var definition = requireInterface(rule, trim(body.target().primaryKey()), lang);
            var values = new LinkedHashMap<String, Object>();
            values.put("name", Objects.toString(definition.get("name"), ""));
            values.put("showName", Objects.toString(definition.get("showName"), ""));
            values.put("desc", Objects.toString(definition.get("desc"), ""));
            values.putAll(rawValues);
            List<ObjectNode> fields = new ArrayList<>();
            fields.add(field("/name", msg(lang, "Admin.interface.name"), true,
                    PanelFormFields.text(false), PanelFormFields.schema("string"), true));
            fields.add(field("/showName", msg(lang, "Admin.form.showName"), true,
                    PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), false));
            fields.add(field("/desc", msg(lang, "Admin.form.desc"), false,
                    PanelFormFields.text(true, 400), PanelFormFields.stringSchema(400), false));
            return form(fields, values, schema(List.of("name", "showName"), Map.of(
                    "name", PanelFormFields.schema("string"),
                    "showName", PanelFormFields.schema("string"),
                    "desc", PanelFormFields.schema("string"))), "/ontology/model/interface/save");
        }
        var values = new LinkedHashMap<String, Object>();
        values.put("name", "");
        values.put("showName", "");
        values.put("desc", "");
        values.put("attributeName", "");
        values.put("attributeShowName", "");
        values.put("attributeType", "varchar");
        values.put("attributeRequired", true);
        values.putAll(rawValues);
        List<ObjectNode> fields = new ArrayList<>();
        fields.add(field("/name", msg(lang, "Admin.interface.name"), true,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), false));
        fields.add(field("/showName", msg(lang, "Admin.form.showName"), true,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), false));
        fields.add(field("/desc", msg(lang, "Admin.form.desc"), false,
                PanelFormFields.text(true, 400), PanelFormFields.stringSchema(400), false));
        fields.add(field("/attributeName", msg(lang, "Admin.interface.firstAttributeName"), true,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), false));
        fields.add(field("/attributeShowName", msg(lang, "Admin.interface.firstAttributeShowName"), false,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), false));
        fields.add(field("/attributeType", msg(lang, "Admin.form.type"), true,
                PanelFormFields.select(typeOptions(lang)), PanelFormFields.schema("string"), false));
        fields.add(field("/attributeRequired", msg(lang, "Admin.interface.required"), false,
                PanelFormFields.switchControl(), PanelFormFields.schema("boolean"), false));
        return form(fields, values, schema(
                List.of("name", "showName", "attributeName", "attributeType"), Map.of(
                        "name", PanelFormFields.schema("string"),
                        "showName", PanelFormFields.schema("string"),
                        "desc", PanelFormFields.schema("string"),
                        "attributeName", PanelFormFields.schema("string"),
                        "attributeShowName", PanelFormFields.schema("string"),
                        "attributeType", PanelFormFields.schema("string"),
                        "attributeRequired", PanelFormFields.schema("boolean"))), "/ontology/model/interface/save");
    }

    @Override
    public FormDescription interfaceAttributeForm(FormRequest body, String domainId, String lang) {
        var rule = rule(domainId);
        boolean edit = "object".equals(body.target() == null ? null : body.target().kind());
        var rawValues = body.values() == null ? Map.<String, Object>of() : body.values();
        String interfaceName = "";
        Map<String, Object> attribute = null;
        if (edit) {
            var key = parseKey(body.target().primaryKey(), lang);
            interfaceName = key.getFirst();
            attribute = requireAttribute(requireInterface(rule, interfaceName, lang), key.get(1), lang);
        } else {
            interfaceName = formString(rawValues, "interfaceName");
        }
        var values = new LinkedHashMap<String, Object>();
        values.put("interfaceName", interfaceName);
        values.put("name", attribute == null ? "" : Objects.toString(attribute.get("name"), ""));
        values.put("showName", attribute == null ? "" : Objects.toString(attribute.get("showName"), ""));
        values.put("type", attribute == null ? "varchar" : Objects.toString(attribute.get("type"), "varchar"));
        values.put("required", attribute != null && Boolean.TRUE.equals(attribute.get("required")));
        values.put("attrDesc", attribute == null ? "" : Objects.toString(attribute.get("attrDesc"), ""));
        values.putAll(rawValues);
        List<ObjectNode> fields = new ArrayList<>();
        fields.add(field("/interfaceName", msg(lang, "Admin.interface.interface"), true,
                PanelFormFields.text(false), PanelFormFields.schema("string"), true));
        fields.add(field("/name", msg(lang, "Admin.interface.attributeName"), true,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), edit));
        fields.add(field("/type", msg(lang, "Admin.form.type"), true,
                PanelFormFields.select(typeOptions(lang)), PanelFormFields.schema("string"), edit));
        fields.add(field("/showName", msg(lang, "Admin.form.showName"), true,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), false));
        fields.add(field("/required", msg(lang, "Admin.interface.required"), false,
                PanelFormFields.switchControl(), PanelFormFields.schema("boolean"), false));
        fields.add(field("/attrDesc", msg(lang, "Admin.form.desc"), false,
                PanelFormFields.text(true, 400), PanelFormFields.stringSchema(400), false));
        return form(fields, values, schema(
                List.of("interfaceName", "name", "type", "showName"), Map.of(
                        "interfaceName", PanelFormFields.schema("string"),
                        "name", PanelFormFields.schema("string"),
                        "type", PanelFormFields.schema("string"),
                        "showName", PanelFormFields.schema("string"),
                        "required", PanelFormFields.schema("boolean"),
                        "attrDesc", PanelFormFields.schema("string"))), "/ontology/model/interface-attribute/save");
    }

    @Override
    public FormDescription interfaceRelationshipForm(FormRequest body, String domainId, String lang) {
        var rule = rule(domainId);
        boolean edit = "object".equals(body.target() == null ? null : body.target().kind());
        var rawValues = body.values() == null ? Map.<String, Object>of() : body.values();
        var values = new LinkedHashMap<String, Object>();
        boolean directionLocked = false;
        if (edit) {
            var key = parseKey(body.target().primaryKey(), lang);
            var relationship = requireRelationship(requireInterface(rule, key.getFirst(), lang), key.get(1), lang);
            var target = map(relationship.get("target"));
            values.put("interfaceName", key.getFirst());
            values.put("name", Objects.toString(relationship.get("name"), ""));
            values.put("targetKind", target == null ? "class" : Objects.toString(target.get("kind"), "class"));
            values.put("targetName", target == null ? "" : Objects.toString(target.get("name"), ""));
            values.put("direction", OntologyInterfaceRegistry.relationshipDirection(relationship));
            values.put("cardinality", Objects.toString(relationship.get("cardinality"), "many"));
            values.put("required", Boolean.TRUE.equals(relationship.get("required")));
            values.put("description", Objects.toString(relationship.get("description"),
                    Objects.toString(relationship.get("desc"), "")));
            directionLocked = implementations(rule, key.getFirst()).stream()
                    .anyMatch(implementation -> OntologyInterfaceRegistry.relationshipMapping(
                            implementation, key.get(1)) != null);
        } else {
            values.put("interfaceName", formString(rawValues, "interfaceName"));
            values.put("name", "");
            values.put("targetKind", "class");
            values.put("targetName", "");
            values.put("direction", OntologyInterfaceRegistry.RELATIONSHIP_DIRECTION_OUTGOING);
            values.put("cardinality", "many");
            values.put("required", false);
            values.put("description", "");
        }
        values.putAll(rawValues);
        String direction = OntologyInterfaceRegistry.normalizeRelationshipDirection(formString(values, "direction"));
        values.put("direction", direction == null
                ? OntologyInterfaceRegistry.RELATIONSHIP_DIRECTION_OUTGOING : direction);
        String targetKind = "interface".equals(formString(values, "targetKind")) ? "interface" : "class";
        values.put("targetKind", targetKind);
        JSONArray targetOptions = relationshipTargetOptions(rule, targetKind);
        String targetName = formString(values, "targetName");
        if (targetOptions.stream().map(JSONObject.class::cast)
                .noneMatch(option -> targetName.equals(option.getString("value")))) {
            values.put("targetName", "");
        }
        List<ObjectNode> fields = new ArrayList<>();
        fields.add(field("/interfaceName", msg(lang, "Admin.interface.interface"), true,
                PanelFormFields.text(false), PanelFormFields.schema("string"), true));
        fields.add(field("/name", msg(lang, "Admin.interface.relationshipName"), true,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), edit));
        fields.add(field("/direction", msg(lang, "Admin.interface.relationshipDirection"), true,
                PanelFormFields.select(JSONArray.of(
                        PanelFormFields.option(
                                OntologyInterfaceRegistry.RELATIONSHIP_DIRECTION_OUTGOING,
                                msg(lang, "Admin.interface.directionOutgoing")),
                        PanelFormFields.option(
                                OntologyInterfaceRegistry.RELATIONSHIP_DIRECTION_INCOMING,
                                msg(lang, "Admin.interface.directionIncoming")))),
                PanelFormFields.schema("string"), directionLocked));
        fields.add(field("/targetKind", msg(lang, "Admin.interface.targetKind"), true,
                PanelFormFields.select(JSONArray.of(
                        PanelFormFields.option("class", msg(lang, "Admin.interface.targetClass")),
                        PanelFormFields.option("interface", msg(lang, "Admin.interface.targetInterface")))),
                PanelFormFields.schema("string"), edit, !edit));
        fields.add(field("/targetName", msg(lang, "Admin.interface.target"), true,
                PanelFormFields.select(targetOptions), PanelFormFields.schema("string"), edit));
        fields.add(field("/cardinality", msg(lang, "Admin.interface.cardinality"), true,
                PanelFormFields.select(JSONArray.of(
                        PanelFormFields.option("one", msg(lang, "Admin.interface.cardinalityOne")),
                        PanelFormFields.option("many", msg(lang, "Admin.interface.cardinalityMany")))),
                PanelFormFields.schema("string"), false));
        fields.add(field("/required", msg(lang, "Admin.interface.required"), false,
                PanelFormFields.switchControl(), PanelFormFields.schema("boolean"), false));
        fields.add(field("/description", msg(lang, "Admin.form.relationDesc"), false,
                PanelFormFields.text(true, 400), PanelFormFields.stringSchema(400), false));
        return form(fields, values, schema(
                List.of("interfaceName", "name", "direction", "targetKind", "targetName", "cardinality"), Map.of(
                        "interfaceName", PanelFormFields.schema("string"),
                        "name", PanelFormFields.schema("string"),
                        "direction", PanelFormFields.schema("string"),
                        "targetKind", PanelFormFields.schema("string"),
                        "targetName", PanelFormFields.schema("string"),
                        "cardinality", PanelFormFields.schema("string"),
                        "required", PanelFormFields.schema("boolean"),
                        "description", PanelFormFields.schema("string"))), "/ontology/model/interface-relationship/save");
    }

    @Override
    public FormDescription interfaceActionForm(FormRequest body, String domainId, String lang) {
        var rule = rule(domainId);
        boolean edit = "object".equals(body.target() == null ? null : body.target().kind());
        var rawValues = body.values() == null ? Map.<String, Object>of() : body.values();
        var values = new LinkedHashMap<String, Object>();
        if (edit) {
            var key = parseKey(body.target().primaryKey(), lang);
            var action = requireAction(requireInterface(rule, key.getFirst(), lang), key.get(1), lang);
            values.put("interfaceName", key.getFirst());
            values.put("name", trim(action.get("name")));
            values.put("showName", trim(action.get("showName")));
            values.put("required", Boolean.TRUE.equals(action.get("required")));
            values.put("description", trim(action.get("description")));
            values.put("parameters", JSON.parseArray(JSON.toJSONString(
                    OntologyInterfaceRegistry.actionParameters(action))));
        } else {
            values.put("interfaceName", formString(rawValues, "interfaceName"));
            values.put("name", "");
            values.put("showName", "");
            values.put("required", false);
            values.put("description", "");
            values.put("parameters", JSONArray.of(defaultObjectKeyParameter()));
        }
        values.putAll(rawValues);

        List<ObjectNode> fields = new ArrayList<>();
        fields.add(field("/interfaceName", msg(lang, "Admin.interface.interface"), true,
                PanelFormFields.text(false), PanelFormFields.schema("string"), true));
        fields.add(field("/name", msg(lang, "Admin.interface.actionName"), true,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), edit));
        fields.add(field("/showName", msg(lang, "Admin.form.showName"), false,
                PanelFormFields.text(false, 80), PanelFormFields.stringSchema(80), false));
        fields.add(field("/required", msg(lang, "Admin.interface.required"), false,
                PanelFormFields.switchControl(), PanelFormFields.schema("boolean"), false));
        fields.add(field("/description", msg(lang, "Admin.form.desc"), false,
                PanelFormFields.text(true, 400), PanelFormFields.stringSchema(400), false));
        JSONObject parameterControl = PanelFormFields.objectArray(
                actionParameterFields(lang), new JSONObject(defaultActionParameter()), null, "inline");
        fields.add(field("/parameters", msg(lang, "Admin.interface.actionParameters"), true,
                parameterControl, PanelFormFields.arraySchema(PanelFormFields.schema("object")), false));
        return form(fields, values, schema(
                List.of("interfaceName", "name", "parameters"), Map.of(
                        "interfaceName", PanelFormFields.schema("string"),
                        "name", PanelFormFields.schema("string"),
                        "showName", PanelFormFields.schema("string"),
                        "required", PanelFormFields.schema("boolean"),
                        "description", PanelFormFields.schema("string"),
                        "parameters", PanelFormFields.arraySchema(PanelFormFields.schema("object")))),
                "/ontology/model/interface-action/save");
    }

    @Override
    public FormDescription interfaceImplementationForm(FormRequest body, String domainId, String lang) {
        var rule = rule(domainId);
        boolean edit = "object".equals(body.target() == null ? null : body.target().kind());
        var rawValues = body.values() == null ? Map.<String, Object>of() : body.values();
        String interfaceName;
        String className;
        Map<String, Object> implementation = null;
        if (edit) {
            var key = parseKey(body.target().primaryKey(), lang);
            interfaceName = key.getFirst();
            className = key.get(1);
            implementation = OntologyInterfaceRegistry.implementation(rule, interfaceName, className);
            if (implementation == null) {
                throw OntologyModelException.notFound("INTERFACE_IMPLEMENTATION_NOT_FOUND",
                        msg(lang, "Admin.interface.implementationMissing"));
            }
        } else {
            interfaceName = formString(rawValues, "interfaceName");
            className = formString(rawValues, "className");
        }
        var definition = interfaceName.isEmpty() ? null : requireInterface(rule, interfaceName, lang);
        var values = new LinkedHashMap<String, Object>();
        values.put("interfaceName", interfaceName);
        values.put("className", className);
        if (implementation != null) {
            var attrMappings = map(implementation.get("attributes"));
            if (attrMappings != null) {
                for (var entry : attrMappings.entrySet()) {
                    values.put(ATTRIBUTE_PREFIX + entry.getKey(), entry.getValue());
                }
            }
            var relMappings = map(implementation.get("relationships"));
            if (relMappings != null) {
                for (var entry : relMappings.entrySet()) {
                    if (entry.getValue() instanceof Map<?, ?> mapping) {
                        values.put(RELATIONSHIP_PREFIX + entry.getKey(), mapping.get("relation"));
                    }
                }
            }
            for (var action : actionDefs(definition)) {
                String actionName = trim(action.get("name"));
                String mapped = OntologyInterfaceRegistry.actionMapping(implementation, actionName);
                if (mapped != null) values.put(ACTION_PREFIX + actionName, mapped);
            }
        }
        if ("/className".equals(body.changedField())) {
            var cleared = new LinkedHashMap<String, Object>();
            rawValues.forEach((key, value) -> {
                if (!key.startsWith(ATTRIBUTE_PREFIX) && !key.startsWith(RELATIONSHIP_PREFIX)
                        && !key.startsWith(ACTION_PREFIX)) cleared.put(key, value);
            });
            rawValues = cleared;
        }
        values.putAll(rawValues);
        className = formString(values, "className");
        values.put("className", className);
        List<ObjectNode> fields = new ArrayList<>();
        fields.add(field("/interfaceName", msg(lang, "Admin.interface.interface"), true,
                PanelFormFields.hidden(), PanelFormFields.schema("string"), true));
        JSONArray classOptions = classNameOptions(rule, interfaceName, edit ? className : null);
        fields.add(field("/className", msg(lang, "Admin.interface.implementationClass"), true,
                edit ? PanelFormFields.hidden() : PanelFormFields.select(classOptions),
                PanelFormFields.schema("string"), edit, !edit));

        if (definition != null && !className.isEmpty() && findClass(rule, className) != null) {
            var classDef = findClass(rule, className);
            for (var attribute : attributes(definition)) {
                String attrName = trim(attribute.get("name"));
                String key = ATTRIBUTE_PREFIX + attrName;
                if (!values.containsKey(key)) {
                    values.put(key, defaultAttributeMapping(classDef, attribute));
                }
                JSONArray options = compatibleAttributes(classDef, normalizeType(attribute.get("type")));
                String label = msg(lang, "Admin.interface.attributeMapping")
                        .replace("{name}", visibleLabel(attribute))
                        .replace("{type}", normalizeType(attribute.get("type")));
                fields.add(field("/" + key, label, Boolean.TRUE.equals(attribute.get("required")),
                        PanelFormFields.select(options), PanelFormFields.schema("string"), false));
            }
            for (var relationship : relationships(definition)) {
                String relName = trim(relationship.get("name"));
                String key = RELATIONSHIP_PREFIX + relName;
                JSONArray options = compatibleRelationships(rule, className, relationship);
                choices(values, key, options);
                String label = msg(lang, "Admin.interface.relationshipMapping")
                        .replace("{name}", visibleLabel(relationship));
                fields.add(field("/" + key, label, Boolean.TRUE.equals(relationship.get("required")),
                        PanelFormFields.select(options), PanelFormFields.schema("string"), false));
            }
            for (var action : actionDefs(definition)) {
                String actionName = trim(action.get("name"));
                String key = ACTION_PREFIX + actionName;
                JSONArray options = compatibleActions(definition, action, domainId);
                choices(values, key, options);
                String label = msg(lang, "Admin.interface.actionMapping")
                        .replace("{name}", visibleLabel(action));
                fields.add(field("/" + key, label, Boolean.TRUE.equals(action.get("required")),
                        PanelFormFields.select(options), PanelFormFields.schema("string"), false));
            }
        }
        Map<String, JSONObject> properties = new LinkedHashMap<>();
        List<String> required = new ArrayList<>();
        properties.put("interfaceName", PanelFormFields.schema("string"));
        properties.put("className", PanelFormFields.schema("string"));
        required.add("interfaceName");
        required.add("className");
        for (ObjectNode field : fields) {
            String path = field.get("path").asText();
            String key = path.substring(1);
            properties.put(key, PanelFormFields.schema("string"));
            if (field.get("required").asBoolean() && !required.contains(key)) required.add(key);
        }
        return form(fields, values, schema(required, properties), "/ontology/model/interface-implementation/save");
    }

    private void validateMappings(
            Map<String, Object> rule,
            Map<String, Object> definition,
            String className,
            Map<String, Object> classDef,
            InterfaceImplementationInput raw,
            List<ObjectNode> errors,
            String lang,
            String domainId) {
        if (classDef == null || className.isEmpty()) return;
        var attributes = nullSafe(raw.attributes());
        for (var attribute : attributes(definition)) {
            String attrName = trim(attribute.get("name"));
            String mapping = trim(attributes.get(attrName));
            if (mapping.isEmpty()) {
                if (Boolean.TRUE.equals(attribute.get("required"))) {
                    errors.add(field(ATTRIBUTE_PREFIX + attrName, "required",
                            msg(lang, "Admin.interface.mappingRequired").replace("{name}", visibleLabel(attribute))));
                }
                continue;
            }
            var target = attributeByName(classDef, mapping);
            if (target == null || Boolean.FALSE.equals(target.get("enable"))) {
                errors.add(field(ATTRIBUTE_PREFIX + attrName, "not_found",
                        msg(lang, "Admin.interface.classAttributeMissing").replace("{name}", mapping)));
                continue;
            }
            if (!Objects.equals(normalizeType(attribute.get("type")), normalizeType(target.get("type")))) {
                errors.add(field(ATTRIBUTE_PREFIX + attrName, "invalid_option",
                        msg(lang, "Admin.interface.attributeTypeMismatch").replace("{name}", mapping)));
            }
        }
        var relationMappings = raw.relationships() == null ? Map.<String, InterfaceRelationshipMapping>of() : raw.relationships();
        Map<String, Map<String, Object>> concreteRelations = relationshipDefinitions(rule);
        for (var relationship : relationships(definition)) {
            String relName = trim(relationship.get("name"));
            var mapping = relationMappings.get(relName);
            String relationName = mapping == null ? "" : trim(mapping.relation());
            if (relationName.isEmpty()) {
                if (Boolean.TRUE.equals(relationship.get("required"))) {
                    errors.add(field(RELATIONSHIP_PREFIX + relName, "required",
                            msg(lang, "Admin.interface.mappingRequired").replace("{name}", visibleLabel(relationship))));
                }
                continue;
            }
            var concrete = concreteRelations.get(relationName);
            if (concrete == null) {
                errors.add(field(RELATIONSHIP_PREFIX + relName, "not_found",
                        msg(lang, "Admin.interface.relationshipMissing").replace("{name}", relationName)));
                continue;
            }
            boolean incoming = OntologyInterfaceRegistry.relationshipIncoming(relationship);
            String counterpartClass = incoming ? trim(concrete.get("fromclass")) : trim(concrete.get("toclass"));
            String implementationClass = incoming ? trim(concrete.get("toclass")) : trim(concrete.get("fromclass"));
            if (!className.equals(implementationClass)) {
                errors.add(field(RELATIONSHIP_PREFIX + relName, "invalid_option",
                        msg(lang, incoming ? "Admin.interface.relationshipDirectionMismatch"
                                : "Admin.interface.relationshipSourceMismatch")));
                continue;
            }
            var target = map(relationship.get("target"));
            String kind = target == null ? "class" : trim(target.get("kind"));
            String targetName = target == null ? "" : trim(target.get("name"));
            if ("class".equals(kind) && !targetName.equals(counterpartClass)
                    || "interface".equals(kind)
                            && OntologyInterfaceRegistry.implementation(rule, targetName, counterpartClass) == null) {
                errors.add(field(RELATIONSHIP_PREFIX + relName, "invalid_option",
                        msg(lang, "Admin.interface.relationshipTargetMismatch")));
            }
        }

        var actionMappings = nullSafe(raw.actions());
        var actions = new LinkedHashMap<String, Map<String, Object>>();
        for (var action : actionDefs(definition)) actions.put(trim(action.get("name")), action);
        for (var entry : actionMappings.entrySet()) {
            if (!actions.containsKey(entry.getKey())) {
                errors.add(field(ACTION_PREFIX + entry.getKey(), "not_found",
                        msg(lang, "Admin.interface.actionMappingUnknown").replace("{name}", entry.getKey())));
            }
        }
        for (var entry : actions.entrySet()) {
            String actionName = entry.getKey();
            String actionId = trim(actionMappings.get(actionName));
            if (actionId.isEmpty()) {
                if (Boolean.TRUE.equals(entry.getValue().get("required"))) {
                    errors.add(field(ACTION_PREFIX + actionName, "required",
                            msg(lang, "Admin.interface.mappingRequired")
                                    .replace("{name}", visibleLabel(entry.getValue()))));
                }
                continue;
            }
            var action = actionService == null ? null : actionService.queryById(actionId);
            String refusal = actionMappingRefusal(action, entry.getValue(), domainId);
            if (refusal != null) {
                errors.add(field(ACTION_PREFIX + actionName, "invalid_option",
                        msg(lang, refusal).replace("{name}", visibleLabel(entry.getValue()))));
            }
        }
    }

    private static Map<String, Object> implementationMap(
            Map<String, Object> rule, Map<String, Object> definition,
            InterfaceImplementationInput raw, String className) {
        var implementation = new LinkedHashMap<String, Object>();
        implementation.put("interface", trim(raw.interfaceName()));
        implementation.put("className", className);
        implementation.put("attributes", new LinkedHashMap<>(nullSafe(raw.attributes())));
        implementation.put("relationships", relationshipMaps(rule, definition, raw.relationships()));
        implementation.put("actions", actionMaps(raw.actions()));
        return implementation;
    }

    private static Map<String, String> actionMaps(Map<String, String> raw) {
        var result = new LinkedHashMap<String, String>();
        if (raw == null) return result;
        raw.forEach((name, actionId) -> {
            if (name != null && !name.isBlank() && actionId != null && !actionId.isBlank()) {
                result.put(name.trim(), actionId.trim());
            }
        });
        return result;
    }

    private static Map<String, Object> relationshipMaps(
            Map<String, Object> rule, Map<String, Object> definition,
            Map<String, InterfaceRelationshipMapping> raw) {
        var result = new LinkedHashMap<String, Object>();
        if (raw == null) return result;
        var concreteRelations = relationshipDefinitions(rule);
        raw.forEach((name, mapping) -> {
            if (mapping == null || trim(mapping.relation()).isEmpty()) return;
            var value = new LinkedHashMap<String, Object>();
            value.put("relation", trim(mapping.relation()));
            var concrete = concreteRelations.get(trim(mapping.relation()));
            Map<String, Object> contract = OntologyInterfaceRegistry.relationshipContract(definition, name);
            boolean incoming = OntologyInterfaceRegistry.relationshipIncoming(contract);
            value.put("targetClass", concrete == null
                    ? trim(mapping.targetClass())
                    : trim(concrete.get(incoming ? "fromclass" : "toclass")));
            result.put(name, value);
        });
        return result;
    }

    private InterfaceView interfaceView(Map<String, Object> rule, Map<String, Object> definition) {
        String name = trim(definition.get("name"));
        return new InterfaceView(name, trim(definition.get("showName")), trim(definition.get("desc")),
                attributes(definition).size(), relationships(definition).size(), actionDefs(definition).size(),
                implementations(rule, name).size());
    }

    private InterfaceAttributeView attributeView(String interfaceName, Map<String, Object> attribute) {
        return new InterfaceAttributeView(interfaceName, trim(attribute.get("name")),
                trim(attribute.get("showName")), normalizeType(attribute.get("type")),
                Boolean.TRUE.equals(attribute.get("required")), trim(attribute.get("attrDesc")));
    }

    private InterfaceRelationshipView relationshipView(String interfaceName, Map<String, Object> relationship) {
        var target = map(relationship.get("target"));
        return new InterfaceRelationshipView(interfaceName, trim(relationship.get("name")),
                target == null ? "" : trim(target.get("kind")),
                target == null ? "" : trim(target.get("name")),
                OntologyInterfaceRegistry.relationshipDirection(relationship),
                trim(relationship.get("cardinality")), Boolean.TRUE.equals(relationship.get("required")),
                Objects.toString(relationship.get("description"),
                        Objects.toString(relationship.get("desc"), "")));
    }

    private InterfaceActionView actionView(String interfaceName, Map<String, Object> action) {
        List<InterfaceActionParameter> parameters = OntologyInterfaceRegistry.actionParameters(action).stream()
                .map(parameter -> new InterfaceActionParameter(
                        trim(parameter.get("name")), trim(parameter.get("type")),
                        trim(parameter.get("description"))))
                .toList();
        String name = trim(action.get("name"));
        String showName = trim(action.get("showName"));
        return new InterfaceActionView(interfaceName, name,
                showName.isEmpty() ? name : showName,
                Boolean.TRUE.equals(action.get("required")), parameters, trim(action.get("description")));
    }

    private InterfaceImplementationView implementationView(
            Map<String, Object> rule, String interfaceName, Map<String, Object> implementation) {
        String className = trim(implementation.get("className"));
        var classDef = findClass(rule, className);
        Map<?, ?> attrs = implementation.get("attributes") instanceof Map<?, ?> map ? map : Map.of();
        Map<?, ?> relations = implementation.get("relationships") instanceof Map<?, ?> map ? map : Map.of();
        Map<?, ?> actions = implementation.get("actions") instanceof Map<?, ?> map ? map : Map.of();
        return new InterfaceImplementationView(interfaceName, className, classLabel(rule, className),
                attrs.size(), relations.size(), actions.size());
    }

    private JSONArray classNameOptions(Map<String, Object> rule, String interfaceName, String current) {
        Set<String> implemented = new HashSet<>();
        for (var implementation : implementations(rule, interfaceName)) {
            implemented.add(trim(implementation.get("className")));
        }
        JSONArray result = new JSONArray();
        for (var classDef : classDefinitions(rule)) {
            String name = trim(classDef.get("className"));
            if (name.isEmpty() || implemented.contains(name) && !name.equals(current)) continue;
            result.add(PanelFormFields.option(name, classLabel(rule, name)));
        }
        return result;
    }

    private JSONArray relationshipTargetOptions(Map<String, Object> rule, String kind) {
        JSONArray result = new JSONArray();
        if ("class".equals(kind)) {
            for (var classDef : classDefinitions(rule)) {
                String name = trim(classDef.get("className"));
                if (!name.isEmpty()) result.add(PanelFormFields.option(name, classLabel(rule, name)));
            }
        } else {
            for (var definition : OntologyInterfaceRegistry.definitions(rule)) {
                String name = trim(definition.get("name"));
                if (!name.isEmpty()) result.add(PanelFormFields.option(name, visibleLabel(definition)));
            }
        }
        return result;
    }

    private JSONArray compatibleAttributes(Map<String, Object> classDef, String type) {
        JSONArray result = new JSONArray();
        for (var attribute : attributes(classDef)) {
            if (Boolean.FALSE.equals(attribute.get("enable"))) continue;
            if (!Objects.equals(type, normalizeType(attribute.get("type")))) continue;
            String name = trim(attribute.get("name"));
            result.add(PanelFormFields.option(name, visibleLabel(attribute)));
        }
        return result;
    }

    private JSONArray compatibleRelationships(
            Map<String, Object> rule, String className, Map<String, Object> relationship) {
        var target = map(relationship.get("target"));
        String kind = target == null ? "class" : trim(target.get("kind"));
        String targetName = target == null ? "" : trim(target.get("name"));
        boolean incoming = OntologyInterfaceRegistry.relationshipIncoming(relationship);
        JSONArray result = new JSONArray();
        for (var entry : relationshipDefinitions(rule).entrySet()) {
            var definition = entry.getValue();
            String fromClass = trim(definition.get("fromclass"));
            String toClass = trim(definition.get("toclass"));
            if (!className.equals(incoming ? toClass : fromClass)) continue;
            String counterpartClass = incoming ? fromClass : toClass;
            boolean matches = "class".equals(kind) ? targetName.equals(counterpartClass)
                    : OntologyInterfaceRegistry.implementation(rule, targetName, counterpartClass) != null;
            if (!matches) continue;
            String desc = trim(definition.get("desc"));
            result.add(PanelFormFields.option(entry.getKey(),
                    desc.isEmpty() ? entry.getKey() : desc + " (" + entry.getKey() + ")"));
        }
        return result;
    }

    private JSONArray compatibleActions(
            Map<String, Object> definition, Map<String, Object> actionDef, String domainId) {
        JSONArray result = new JSONArray();
        if (actionService == null) return result;
        for (Action action : actionService.queryList(null, null, null, domainId)) {
            if (actionMappingRefusal(action, actionDef, domainId) != null) continue;
            String label = trim(action.getName());
            if (label.isEmpty()) label = action.getId();
            String description = trim(action.getDescription());
            result.add(PanelFormFields.option(action.getId(), label,
                    description.isEmpty() ? null : description, false, null));
        }
        return result;
    }

    private String actionMappingRefusal(Action action, Map<String, Object> actionDef, String domainId) {
        if (action == null || action.getFunction() == null) return "Admin.interface.actionMissing";
        if (domainId != null && !domainId.equals(action.getDomainId())) return "Admin.interface.actionMissing";
        Function function = action.getFunction();
        if (!Function.OPERATION_WRITE.equals(function.getOperation())) return "Admin.interface.actionNotWrite";
        if (Parameter.hasFileParameter(function.getParameters())) return "Admin.interface.actionFileUnsupported";
        if (Action.APPROVAL_HUMAN.equals(action.getApprovalMode())
                || Action.APPROVAL_TWO_KEYS.equals(action.getApprovalMode())) {
            return "Admin.interface.actionApprovalUnsupported";
        }
        List<Parameter> actual = function.getParameters() == null ? List.of() : function.getParameters();
        List<Map<String, Object>> expected = OntologyInterfaceRegistry.actionParameters(actionDef);
        if (actual.size() != expected.size()) return "Admin.interface.actionParametersMismatch";
        for (int i = 0; i < expected.size(); i++) {
            Parameter parameter = actual.get(i);
            Map<String, Object> contract = expected.get(i);
            if (parameter == null
                    || !Objects.equals(trim(contract.get("name")), trim(parameter.getName()))
                    || !Objects.equals(trim(contract.get("type")), trim(parameter.getType()))) {
                return "Admin.interface.actionParametersMismatch";
            }
        }
        return null;
    }

    private void validateActionDefinitionChange(
            Map<String, Object> rule,
            Map<String, Object> definition,
            Map<String, Object> candidate,
            String domainId,
            String lang) {
        String actionName = trim(candidate.get("name"));
        for (var implementation : implementations(rule, trim(definition.get("name")))) {
            String actionId = OntologyInterfaceRegistry.actionMapping(implementation, actionName);
            if (actionId == null) continue;
            Action action = actionService == null ? null : actionService.queryById(actionId);
            if (actionMappingRefusal(action, candidate, domainId) != null) {
                throw validation(lang, "parameters", "invalid_option",
                        msg(lang, "Admin.interface.actionParametersIncompatible")
                                .replace("{name}", visibleLabel(candidate)));
            }
        }
    }

    private List<Map<String, Object>> normalizeActionParameters(
            List<InterfaceActionParameter> raw, List<ObjectNode> errors, String lang) {
        if (raw == null || raw.isEmpty()) {
            errors.add(field("parameters", "required", msg(lang, "Admin.interface.actionParametersRequired")));
            return List.of();
        }
        List<Map<String, Object>> result = new ArrayList<>();
        Set<String> names = new HashSet<>();
        for (int i = 0; i < raw.size(); i++) {
            InterfaceActionParameter parameter = raw.get(i);
            String name = parameter == null ? "" : trim(parameter.name());
            String type = parameter == null ? "" : trim(parameter.type());
            String description = parameter == null ? "" : trim(parameter.description());
            if (name.isEmpty() || !NAME_PATTERN.matcher(name).matches() || !names.add(name)) {
                errors.add(field("parameters[" + i + "].name", "invalid_format",
                        msg(lang, "Admin.interface.actionParameterNameInvalid")));
            }
            if (!ACTION_PARAMETER_TYPES.contains(type)) {
                errors.add(field("parameters[" + i + "].type", "invalid_option",
                        msg(lang, "Admin.interface.actionParameterTypeInvalid")));
            }
            if (i == 0 && (!"objectKey".equals(name) || !Parameter.TYPE_STRING.equals(type))) {
                errors.add(field("parameters[0].name", "invalid_option",
                        msg(lang, "Admin.interface.actionFirstParameterInvalid")));
            }
            var item = new LinkedHashMap<String, Object>();
            item.put("name", name);
            item.put("type", type);
            item.put("description", description);
            result.add(item);
        }
        return result;
    }

    private JSONArray actionParameterFields(String lang) {
        JSONArray fields = new JSONArray();
        fields.add(PanelFormFields.field("/name", msg(lang, "PanelForm.name"),
                PanelFormFields.text(false), PanelFormFields.schema("string"),
                true, false, null, null, false));
        JSONArray typeOptions = new JSONArray();
        for (String type : ACTION_PARAMETER_TYPES) {
            typeOptions.add(PanelFormFields.option(type, type));
        }
        fields.add(PanelFormFields.field("/type", msg(lang, "Admin.form.type"),
                PanelFormFields.select(typeOptions), PanelFormFields.schema("string"),
                true, false, null, null, false));
        fields.add(PanelFormFields.field("/description", msg(lang, "Admin.form.desc"),
                PanelFormFields.text(false), PanelFormFields.schema("string"),
                false, false, null, null, false));
        return fields;
    }

    private static JSONObject defaultActionParameter() {
        return JSONObject.of("name", "", "type", Parameter.TYPE_STRING, "description", "");
    }

    private static JSONObject defaultObjectKeyParameter() {
        return JSONObject.of("name", "objectKey", "type", Parameter.TYPE_STRING, "description", "");
    }

    private static String defaultAttributeMapping(Map<String, Object> classDef, Map<String, Object> attribute) {
        String expected = trim(attribute.get("name"));
        var matching = attributeByName(classDef, expected);
        return matching != null
                && !Boolean.FALSE.equals(matching.get("enable"))
                && Objects.equals(normalizeType(matching.get("type")), normalizeType(attribute.get("type")))
                ? expected : "";
    }

    private static void choices(Map<String, Object> values, String key, JSONArray options) {
        String current = formString(values, key);
        if (options.stream().map(JSONObject.class::cast)
                .noneMatch(option -> current.equals(option.getString("value")))) {
            values.put(key, "");
        }
    }

    private void ensureRequiredMappingCanBeAdded(
            Map<String, Object> rule, String interfaceName, List<ObjectNode> errors, String lang) {
        if (implementations(rule, interfaceName).isEmpty()) return;
        errors.add(field("required", "invalid_option", msg(lang, "Admin.interface.requiredMappingFirst")));
    }

    private void ensureActionRequiredMappings(
            Map<String, Object> rule, String interfaceName, String actionName,
            List<ObjectNode> errors, String lang) {
        if (implementations(rule, interfaceName).isEmpty()) return;
        boolean missing = implementations(rule, interfaceName).stream()
                .anyMatch(implementation -> OntologyInterfaceRegistry.actionMapping(implementation, actionName) == null);
        if (missing) {
            errors.add(field("required", "invalid_option", msg(lang, "Admin.interface.requiredMappingFirst")));
        }
    }

    private Map<String, Object> requireInterface(Map<String, Object> rule, String name, String lang) {
        var definition = OntologyInterfaceRegistry.definition(rule, trim(name));
        if (definition == null) {
            throw OntologyModelException.notFound("INTERFACE_NOT_FOUND", msg(lang, "Admin.interface.notFound"));
        }
        return definition;
    }

    private Map<String, Object> requireAttribute(Map<String, Object> definition, String name, String lang) {
        var attribute = attributeByName(definition, trim(name));
        if (attribute == null) {
            throw OntologyModelException.notFound("INTERFACE_ATTRIBUTE_NOT_FOUND",
                    msg(lang, "Admin.interface.attributeNotFound"));
        }
        return attribute;
    }

    private Map<String, Object> requireRelationship(Map<String, Object> definition, String name, String lang) {
        for (var relationship : relationships(definition)) {
            if (trim(name).equals(trim(relationship.get("name")))) return relationship;
        }
        throw OntologyModelException.notFound("INTERFACE_RELATIONSHIP_NOT_FOUND",
                msg(lang, "Admin.interface.relationshipNotFound"));
    }

    private Map<String, Object> requireAction(Map<String, Object> definition, String name, String lang) {
        for (var action : actionDefs(definition)) {
            if (trim(name).equals(trim(action.get("name")))) return action;
        }
        throw OntologyModelException.notFound("INTERFACE_ACTION_NOT_FOUND",
                msg(lang, "Admin.interface.actionNotFound"));
    }

    private List<String> parseKey(String primaryKey, String lang) {
        Object parsed;
        try {
            parsed = com.alibaba.fastjson2.JSON.parse(primaryKey);
        } catch (Exception invalid) {
            throw validation(lang, "name", "Invalid key", msg(lang, "Admin.interface.invalidKey"));
        }
        if (parsed instanceof List<?> parts && parts.size() == 2
                && parts.get(0) instanceof String first && parts.get(1) instanceof String second
                && !first.isBlank() && !second.isBlank()) {
            return List.of(first.trim(), second.trim());
        }
        throw validation(lang, "name", "Invalid key", msg(lang, "Admin.interface.invalidKey"));
    }

    private Map<String, Object> rule(String domainId) {
        var rule = adminService.getJSONRule(domainId);
        if (rule == null) throw new IllegalStateException("Ontology model is not initialized");
        return rule;
    }

    private Map<String, Object> rule(User user) {
        return OntologyRuleDraft.copyForUpdate(rule(user.getDomainId()));
    }

    private void write(User user, Map<String, Object> rule) {
        adminService.writeJSONRule(rule, user.getDomainId());
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> interfaceDefinitions(Map<String, Object> rule) {
        Object raw = rule.get(OntologyInterfaceRegistry.INTERFACE_DEFS);
        if (raw instanceof List<?> list) return (List<Map<String, Object>>) list;
        var created = new ArrayList<Map<String, Object>>();
        rule.put(OntologyInterfaceRegistry.INTERFACE_DEFS, created);
        return created;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> implementationDefinitions(Map<String, Object> rule) {
        Object raw = rule.get(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS);
        if (raw instanceof List<?> list) return (List<Map<String, Object>>) list;
        var created = new ArrayList<Map<String, Object>>();
        rule.put(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS, created);
        return created;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> classDefinitions(Map<String, Object> rule) {
        return rule.get("classDef") instanceof List<?> list ? (List<Map<String, Object>>) list : List.of();
    }

    private static Map<String, Object> findClass(Map<String, Object> rule, String className) {
        if (className == null || className.isBlank()) return null;
        for (var definition : classDefinitions(rule)) {
            if (className.equals(trim(definition.get("className")))) return definition;
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> attributes(Map<String, Object> definition) {
        Object raw = definition.get("attrs");
        if (raw instanceof List<?> list) return (List<Map<String, Object>>) list;
        var created = new ArrayList<Map<String, Object>>();
        definition.put("attrs", created);
        return created;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> relationships(Map<String, Object> definition) {
        Object raw = definition.get("relationships");
        if (raw instanceof List<?> list) return (List<Map<String, Object>>) list;
        var created = new ArrayList<Map<String, Object>>();
        definition.put("relationships", created);
        return created;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> actionDefs(Map<String, Object> definition) {
        Object raw = definition.get(OntologyInterfaceRegistry.ACTION_DEFS);
        if (raw instanceof List<?> list) return (List<Map<String, Object>>) list;
        var created = new ArrayList<Map<String, Object>>();
        definition.put(OntologyInterfaceRegistry.ACTION_DEFS, created);
        return created;
    }

    private static List<Map<String, Object>> implementations(Map<String, Object> rule, String interfaceName) {
        return OntologyInterfaceRegistry.implementations(rule, interfaceName);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> map(Object value) {
        return value instanceof Map<?, ?> raw ? (Map<String, Object>) raw : null;
    }

    private static Map<String, Object> attributeByName(Map<String, Object> definition, String name) {
        if (definition == null) return null;
        for (var attribute : attributes(definition)) {
            if (name.equals(trim(attribute.get("name")))) return attribute;
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Map<String, Object>> relationshipDefinitions(Map<String, Object> rule) {
        if (!(rule.get("relationship_rule") instanceof Map<?, ?> raw)) return Map.of();
        Map<String, Map<String, Object>> result = new LinkedHashMap<>();
        raw.forEach((key, value) -> {
            if (value instanceof Map<?, ?> map) result.put(Objects.toString(key), (Map<String, Object>) map);
        });
        return result;
    }

    private static Map<String, String> nullSafe(Map<String, String> values) {
        return values == null ? Map.of() : values;
    }

    private boolean ruleHasType(Map<String, Object> rule, String name) {
        return name != null && !name.isEmpty()
                && (findClass(rule, name) != null || OntologyInterfaceRegistry.definition(rule, name) != null);
    }

    private void validateName(String name, String field, List<ObjectNode> errors, String lang) {
        if (!NAME_PATTERN.matcher(name).matches() || name.startsWith("__ontomato_")) {
            errors.add(field(field, "invalid_format", msg(lang, "Admin.interface.nameInvalid")));
        }
    }

    private void required(List<ObjectNode> errors, String field, String value, String message) {
        if (value == null || value.isBlank()) errors.add(field(field, "required", message));
    }

    private void fail(List<ObjectNode> errors, String lang) {
        if (!errors.isEmpty()) {
            throw OntologyModelException.validation(errors,
                    msg(lang, "Admin.validation.failed") + ": "
                            + String.join("; ", errors.stream().map(error -> error.path("message").asText()).toList()));
        }
    }

    private static ObjectNode field(String field, String code, String message) {
        return FormFields.error("/values/" + field, code, message);
    }

    private OntologyModelException validation(String lang, String field, String code, String message) {
        return OntologyModelException.validation(List.of(field(field, code, message)), message);
    }

    private String msg(String lang, String key) {
        return langService.get(lang, key);
    }

    private static String trim(Object value) {
        return value == null ? "" : value.toString().trim();
    }

    private static String normalizeType(Object value) {
        return OntologyModelService.normalizeAttributeType(trim(value));
    }

    private static String visibleLabel(Map<String, Object> value) {
        String showName = trim(value.get("showName"));
        String name = trim(value.get("name"));
        return showName.isEmpty() ? name : showName;
    }

    private static String classLabel(Map<String, Object> rule, String className) {
        var classDef = findClass(rule, className);
        if (classDef == null) return className;
        String showName = trim(classDef.get("showName"));
        return showName.isEmpty() || showName.equals(className) ? className : showName + " (" + className + ")";
    }

    private static String formString(Map<String, Object> values, String key) {
        return values.get(key) == null ? "" : values.get(key).toString().trim();
    }

    private JSONArray typeOptions(String lang) {
        JSONArray options = new JSONArray();
        for (String type : OntologyModelService.ATTRIBUTE_TYPES) {
            options.add(PanelFormFields.option(type, type));
        }
        return options;
    }

    private ObjectNode field(String path, String label, boolean required, JSONObject control,
            JSONObject valueSchema, boolean readOnly) {
        return field(path, label, required, control, valueSchema, readOnly, false);
    }

    private ObjectNode field(String path, String label, boolean required, JSONObject control,
            JSONObject valueSchema, boolean readOnly, boolean refresh) {
        return ScheduleJson.JSON.valueToTree(PanelFormFields.field(
                path, label, control, valueSchema, required, readOnly, null, null, refresh));
    }

    private FormDescription form(
            List<ObjectNode> fields, Map<String, Object> values, ObjectNode bodySchema, String path) {
        return new FormDescription(fields, values,
                new FormSave("POST", path, bodySchema), List.of());
    }

    private static ObjectNode schema(List<String> required, Map<String, JSONObject> properties) {
        ObjectNode propertiesNode = ScheduleJson.JSON.createObjectNode();
        properties.forEach((key, value) -> propertiesNode.set(key, ScheduleJson.JSON.valueToTree(value)));
        ObjectNode schema = object("type", "object", "properties", propertiesNode, "additionalProperties", false);
        if (!required.isEmpty()) schema.set("required", ScheduleJson.JSON.valueToTree(required));
        return schema;
    }
}
