package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.config.PlatformRefusalException;
import com.alibaba.fastjson2.JSONArray;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OntologyInterfaceService;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceAttributeView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceImplementationView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceView;
import io.ontomato.dataengine.service.OntologyModelService.FormDescription;
import io.ontomato.dataengine.service.OntologyModelService.FormRequest;
import io.ontomato.dataengine.service.OntologyModelService.FormTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;

/** The Java owner reads for the Ontology manager's Interface maintenance page. */
@Configuration(proxyBeanMethods = false)
public class OntologyInterfacePanelReads {
    private static final String INTERFACE = "platform:Interface";

    private final OntologyInterfaceService interfaces;
    private final AuthorizationService authorization;
    private final LangService langService;

    OntologyInterfacePanelReads(OntologyInterfaceService interfaces, AuthorizationService authorization,
            LangService langService) {
        this.interfaces = interfaces;
        this.authorization = authorization;
        this.langService = langService;
    }

    @Bean
    WorkbenchPanelRead interfaceList() {
        return read("list", (domain, lang, parameters, target) -> interfaces.interfaces(domain).stream()
                .map(view -> interfaceRecord(view, lang))
                .toList());
    }

    @Bean
    WorkbenchPanelRead interfaceCount() {
        return read("count", (domain, lang, parameters, target) ->
                Map.of("rows", List.of(), "total", interfaces.interfaces(domain).size()));
    }

    @Bean
    WorkbenchPanelRead interfaceRecord() {
        return read("record", (domain, lang, parameters, target) -> {
            String name = text(parameters.get("primaryKey"));
            return interfaceRecord(interfaces.interfaceView(name, domain, lang), lang);
        });
    }

    @Bean
    WorkbenchPanelRead interfaceForm() {
        return form("form", interfaces::interfaceForm);
    }

    @Bean
    WorkbenchPanelRead interfaceCreateForm() {
        return form("createForm", interfaces::interfaceForm);
    }

    @Bean
    WorkbenchPanelRead interfaceAttributeList() {
        return read("attributes", (domain, lang, parameters, target) -> {
            String interfaceName = text(parameters.get("className"));
            if (interfaceName.isEmpty()) return List.of();
            return interfaces.interfaceAttributes(interfaceName, domain, lang).stream()
                    .map(view -> attributeRecord(view, lang))
                    .toList();
        });
    }

    @Bean
    WorkbenchPanelRead interfaceAttributeForm() {
        return form("attributeForm", interfaces::interfaceAttributeForm);
    }

    @Bean
    WorkbenchPanelRead interfaceAttributeCreateForm() {
        return form("attributeCreateForm", interfaces::interfaceAttributeForm);
    }

    @Bean
    WorkbenchPanelRead interfaceRelationshipList() {
        return read("relationships", (domain, lang, parameters, target) -> {
            String interfaceName = text(parameters.get("className"));
            if (interfaceName.isEmpty()) return List.of();
            return interfaces.interfaceRelationships(interfaceName, domain, lang).stream()
                    .map(view -> relationshipRecord(view, lang))
                    .toList();
        });
    }

    @Bean
    WorkbenchPanelRead interfaceRelationshipForm() {
        return form("relationshipForm", interfaces::interfaceRelationshipForm);
    }

    @Bean
    WorkbenchPanelRead interfaceRelationshipCreateForm() {
        return form("relationshipCreateForm", interfaces::interfaceRelationshipForm);
    }

    @Bean
    WorkbenchPanelRead interfaceActionList() {
        return read("actions", (domain, lang, parameters, target) -> {
            String interfaceName = text(parameters.get("className"));
            if (interfaceName.isEmpty()) return List.of();
            return interfaces.interfaceActions(interfaceName, domain, lang).stream()
                    .map(view -> actionRecord(view, lang))
                    .toList();
        });
    }

    @Bean
    WorkbenchPanelRead interfaceActionForm() {
        return form("actionForm", interfaces::interfaceActionForm);
    }

    @Bean
    WorkbenchPanelRead interfaceActionCreateForm() {
        return form("actionCreateForm", interfaces::interfaceActionForm);
    }

    @Bean
    WorkbenchPanelRead interfaceImplementationList() {
        return read("implementations", (domain, lang, parameters, target) -> {
            String interfaceName = text(parameters.get("className"));
            if (interfaceName.isEmpty()) return List.of();
            return interfaces.interfaceImplementations(interfaceName, domain, lang).stream()
                    .map(view -> implementationRecord(view, lang))
                    .toList();
        });
    }

    @Bean
    WorkbenchPanelRead interfaceImplementationForm() {
        return form("implementationForm", interfaces::interfaceImplementationForm);
    }

    @Bean
    WorkbenchPanelRead interfaceImplementationCreateForm() {
        return form("implementationCreateForm", interfaces::interfaceImplementationForm);
    }

    private WorkbenchPanelRead read(String name, Reader reader) {
        return WorkbenchPanelRead.callerScopedMetadata(INTERFACE, name, (subject, parameters, target) -> {
            requireRead(subject);
            return reader.read(subject.identity().domainId(), LocaleContextHolder.getLocale().toLanguageTag(),
                    parameters, target);
        });
    }

    private WorkbenchPanelRead form(String name, FormReader reader) {
        return read(name, (domain, lang, parameters, target) -> {
            String primaryKey = text(parameters.get("primaryKey"));
            var formTarget = "createForm".equals(name)
                    || List.of("attributeCreateForm", "relationshipCreateForm", "actionCreateForm",
                            "implementationCreateForm").contains(name)
                    ? new FormTarget("draft", null, null)
                    : new FormTarget("object", INTERFACE, primaryKey);
            @SuppressWarnings("unchecked")
            Map<String, Object> values = parameters.get("values") instanceof Map<?, ?> map
                    ? (Map<String, Object>) map : null;
            return reader.read(new FormRequest(formTarget, values, textOrNull(parameters.get("changedField"))), domain, lang);
        });
    }

    private void requireRead(SubjectContext subject) {
        var decision = authorization.decide(subject, new Management(OntologyModelController.Operations.READ));
        if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
    }

    private Map<String, Object> interfaceRecord(InterfaceView view, String lang) {
        var fields = new LinkedHashMap<String, Object>();
        fields.put("name", view.name());
        fields.put("showName", view.showName());
        fields.put("desc", view.desc());
        fields.put("attributeCount", Integer.toString(view.attributeCount()));
        fields.put("relationshipCount", Integer.toString(view.relationshipCount()));
        fields.put("actionCount", Integer.toString(view.actionCount()));
        fields.put("implementationCount", Integer.toString(view.implementationCount()));
        var labels = labels(lang,
                "name", "Admin.interface.name",
                "showName", "Admin.form.showName",
                "desc", "Admin.interface.desc",
                "attributeCount", "Admin.interface.attributeCount",
                "relationshipCount", "Admin.interface.relationshipCount",
                "actionCount", "Admin.interface.actionCount",
                "implementationCount", "Admin.interface.implementationCount");
        var outputs = new LinkedHashMap<String, Object>();
        outputs.put("className", view.name());
        outputs.put("showName", view.showName());
        outputs.put("attributeCount", view.attributeCount());
        outputs.put("relationshipCount", view.relationshipCount());
        outputs.put("actionCount", view.actionCount());
        outputs.put("implementationCount", view.implementationCount());
        return Map.of(
                "primaryKey", view.name(),
                "label", view.displayLabel(),
                "fields", fields,
                "fieldLabels", filterLabels(fields, labels),
                "outputs", outputs);
    }

    private Map<String, Object> attributeRecord(InterfaceAttributeView view, String lang) {
        var fields = new LinkedHashMap<String, Object>();
        fields.put("interfaceName", view.interfaceName());
        fields.put("name", view.name());
        fields.put("showName", view.showName());
        fields.put("type", view.type());
        fields.put("required", Boolean.toString(view.required()));
        fields.put("attrDesc", view.attrDesc());
        var labels = labels(lang,
                "interfaceName", "Admin.interface.interface",
                "name", "Admin.form.name",
                "showName", "Admin.form.showName",
                "type", "Admin.form.type",
                "required", "Admin.interface.required",
                "attrDesc", "Admin.form.desc");
        return Map.of(
                "primaryKey", JSONArray.of(view.interfaceName(), view.name()).toJSONString(),
                "label", visibleLabel(view.showName(), view.name()),
                "fields", fields,
                "fieldLabels", filterLabels(fields, labels));
    }

    private Map<String, Object> relationshipRecord(InterfaceRelationshipView view, String lang) {
        var fields = new LinkedHashMap<String, Object>();
        fields.put("interfaceName", view.interfaceName());
        fields.put("name", view.name());
        fields.put("targetKind", view.targetKind());
        fields.put("targetName", view.targetName());
        fields.put("target", view.targetName());
        fields.put("direction", langService.get(lang,
                OntologyInterfaceRegistry.RELATIONSHIP_DIRECTION_INCOMING.equals(view.direction())
                        ? "Admin.interface.directionIncoming" : "Admin.interface.directionOutgoing"));
        fields.put("cardinality", view.cardinality());
        fields.put("required", Boolean.toString(view.required()));
        fields.put("description", view.description());
        var labels = labels(lang,
                "interfaceName", "Admin.interface.interface",
                "name", "Admin.interface.relationshipName",
                "targetKind", "Admin.interface.targetKind",
                "targetName", "Admin.interface.target",
                "direction", "Admin.interface.relationshipDirection",
                "cardinality", "Admin.interface.cardinality",
                "required", "Admin.interface.required",
                "description", "Admin.form.relationDesc");
        return Map.of(
                "primaryKey", JSONArray.of(view.interfaceName(), view.name()).toJSONString(),
                "label", visibleLabel(view.description(), view.name()),
                "fields", fields,
                "fieldLabels", filterLabels(fields, labels));
    }

    private Map<String, Object> implementationRecord(InterfaceImplementationView view, String lang) {
        var fields = new LinkedHashMap<String, Object>();
        fields.put("interfaceName", view.interfaceName());
        fields.put("className", view.className());
        fields.put("classNameLabel", view.classNameLabel());
        fields.put("attributeMappingCount", Integer.toString(view.attributeMappingCount()));
        fields.put("relationshipMappingCount", Integer.toString(view.relationshipMappingCount()));
        fields.put("actionMappingCount", Integer.toString(view.actionMappingCount()));
        var labels = labels(lang,
                "interfaceName", "Admin.interface.interface",
                "className", "Admin.interface.implementationClass",
                "attributeMappingCount", "Admin.interface.attributeMappingCount",
                "relationshipMappingCount", "Admin.interface.relationshipMappingCount",
                "actionMappingCount", "Admin.interface.actionMappingCount");
        return Map.of(
                "primaryKey", JSONArray.of(view.interfaceName(), view.className()).toJSONString(),
                "label", visibleLabel(view.classNameLabel(), view.className()),
                "fields", fields,
                "fieldLabels", filterLabels(fields, labels));
    }

    private Map<String, Object> actionRecord(InterfaceActionView view, String lang) {
        var fields = new LinkedHashMap<String, Object>();
        fields.put("interfaceName", view.interfaceName());
        fields.put("name", view.name());
        fields.put("showName", view.showName());
        fields.put("required", Boolean.toString(view.required()));
        fields.put("parameters", JSONArray.toJSONString(view.parameters()));
        fields.put("description", view.description());
        var labels = labels(lang,
                "interfaceName", "Admin.interface.interface",
                "name", "Admin.interface.actionName",
                "showName", "Admin.form.showName",
                "required", "Admin.interface.required",
                "parameters", "Admin.interface.actionParameters",
                "description", "Admin.form.desc");
        return Map.of(
                "primaryKey", JSONArray.of(view.interfaceName(), view.name()).toJSONString(),
                "label", visibleLabel(view.showName(), view.name()),
                "fields", fields,
                "fieldLabels", filterLabels(fields, labels));
    }

    private Map<String, String> labels(String lang, String... pairs) {
        var result = new LinkedHashMap<String, String>();
        for (int i = 0; i < pairs.length; i += 2) {
            result.put(pairs[i], langService.get(lang, pairs[i + 1]));
        }
        return result;
    }

    private static Map<String, String> filterLabels(Map<String, Object> fields, Map<String, String> labels) {
        var result = new LinkedHashMap<>(labels);
        result.keySet().retainAll(fields.keySet());
        return result;
    }

    private static String visibleLabel(String label, String fallback) {
        String value = Objects.toString(label, "").trim();
        return value.isEmpty() ? fallback : value;
    }

    private static String text(Object value) {
        return value == null ? "" : value.toString().trim();
    }

    private static String textOrNull(Object value) {
        String text = text(value);
        return text.isEmpty() ? null : text;
    }

    @FunctionalInterface
    private interface Reader {
        Object read(String domainId, String lang, Map<String, Object> parameters, ExecutionTarget target);
    }

    @FunctionalInterface
    private interface FormReader {
        FormDescription read(FormRequest request, String domainId, String lang);
    }
}
