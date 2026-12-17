package io.ontomato.dataengine.service;

import com.fasterxml.jackson.annotation.JsonProperty;
import io.ontomato.dataengine.core.bean.User;
import java.util.List;
import java.util.Map;

/** Owner of Interface definitions, implementation mappings and their model forms. */
public interface OntologyInterfaceService {
    record InterfaceView(String name, String showName, String desc, int attributeCount,
            int relationshipCount, int actionCount, int implementationCount) {
        @JsonProperty("displayLabel")
        public String displayLabel() {
            return OntologyModelService.objectTypeLabel(name, showName);
        }
    }

    record InterfaceAttributeView(String interfaceName, String name, String showName, String type,
            boolean required, String attrDesc) {
    }

    record InterfaceRelationshipView(String interfaceName, String name, String targetKind, String targetName,
            String direction, String cardinality, boolean required, String description) {
    }

    record InterfaceActionParameter(String name, String type, String description) {
    }

    record InterfaceActionView(String interfaceName, String name, String showName, boolean required,
            List<InterfaceActionParameter> parameters, String description) {
    }

    record InterfaceImplementationView(String interfaceName, String className, String classNameLabel,
            int attributeMappingCount, int relationshipMappingCount, int actionMappingCount) {
    }

    record InterfaceCreate(String name, String showName, String desc, String attributeName,
            String attributeShowName, String attributeType, Boolean attributeRequired) {
    }

    record InterfaceUpdate(String showName, String desc) {
    }

    record InterfaceAttributeCreate(String interfaceName, String name, String showName, String type,
            Boolean required, String attrDesc) {
    }

    record InterfaceAttributeUpdate(String interfaceName, String name, String showName, Boolean required,
            String attrDesc) {
    }

    record InterfaceRelationshipCreate(String interfaceName, String name, String targetKind, String targetName,
            String cardinality, Boolean required, String description, String direction) {
        public InterfaceRelationshipCreate(String interfaceName, String name, String targetKind, String targetName,
                String cardinality, Boolean required, String description) {
            this(interfaceName, name, targetKind, targetName, cardinality, required, description, "outgoing");
        }
    }

    record InterfaceRelationshipUpdate(String interfaceName, String name, String cardinality, Boolean required,
            String description, String direction) {
        public InterfaceRelationshipUpdate(String interfaceName, String name, String cardinality, Boolean required,
                String description) {
            this(interfaceName, name, cardinality, required, description, null);
        }
    }

    record InterfaceRelationshipMapping(String relation, String targetClass) {
    }

    record InterfaceImplementationInput(String interfaceName, String className, Map<String, String> attributes,
            Map<String, InterfaceRelationshipMapping> relationships, Map<String, String> actions) {
        public InterfaceImplementationInput(String interfaceName, String className, Map<String, String> attributes,
                Map<String, InterfaceRelationshipMapping> relationships) {
            this(interfaceName, className, attributes, relationships, Map.of());
        }
    }

    record InterfaceActionCreate(String interfaceName, String name, String showName, Boolean required,
            List<InterfaceActionParameter> parameters, String description) {
    }

    record InterfaceActionUpdate(String interfaceName, String name, String showName, Boolean required,
            List<InterfaceActionParameter> parameters, String description) {
    }

    List<InterfaceView> interfaces(String domainId);

    InterfaceView interfaceView(String name, String domainId, String lang);

    List<InterfaceAttributeView> interfaceAttributes(String interfaceName, String domainId, String lang);

    List<InterfaceRelationshipView> interfaceRelationships(String interfaceName, String domainId, String lang);

    List<InterfaceActionView> interfaceActions(String interfaceName, String domainId, String lang);

    List<InterfaceImplementationView> interfaceImplementations(String interfaceName, String domainId, String lang);

    InterfaceView createInterface(InterfaceCreate body, User user, String lang);

    InterfaceView updateInterface(String name, InterfaceUpdate body, User user, String lang);

    void deleteInterface(String name, User user, String lang);

    InterfaceAttributeView createInterfaceAttribute(InterfaceAttributeCreate body, User user, String lang);

    InterfaceAttributeView updateInterfaceAttribute(InterfaceAttributeUpdate body, User user, String lang);

    void deleteInterfaceAttribute(String interfaceName, String name, User user, String lang);

    InterfaceRelationshipView createInterfaceRelationship(InterfaceRelationshipCreate body, User user, String lang);

    InterfaceRelationshipView updateInterfaceRelationship(InterfaceRelationshipUpdate body, User user, String lang);

    void deleteInterfaceRelationship(String interfaceName, String name, User user, String lang);

    InterfaceActionView createInterfaceAction(InterfaceActionCreate body, User user, String lang);

    InterfaceActionView updateInterfaceAction(InterfaceActionUpdate body, User user, String lang);

    void deleteInterfaceAction(String interfaceName, String name, User user, String lang);

    InterfaceImplementationView createInterfaceImplementation(InterfaceImplementationInput body, User user, String lang);

    InterfaceImplementationView updateInterfaceImplementation(InterfaceImplementationInput body, User user, String lang);

    void deleteInterfaceImplementation(String interfaceName, String className, User user, String lang);

    OntologyModelService.FormDescription interfaceForm(
            OntologyModelService.FormRequest body, String domainId, String lang);

    OntologyModelService.FormDescription interfaceAttributeForm(
            OntologyModelService.FormRequest body, String domainId, String lang);

    OntologyModelService.FormDescription interfaceRelationshipForm(
            OntologyModelService.FormRequest body, String domainId, String lang);

    OntologyModelService.FormDescription interfaceActionForm(
            OntologyModelService.FormRequest body, String domainId, String lang);

    OntologyModelService.FormDescription interfaceImplementationForm(
            OntologyModelService.FormRequest body, String domainId, String lang);
}
