package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterProvider;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.References;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionParameter;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceAttributeCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceImplementationInput;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipMapping;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceUpdate;
import io.ontomato.dataengine.service.OntologyModelService.FormRequest;
import io.ontomato.dataengine.service.OntologyModelService.FormTarget;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeUpdate;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/** Interface maintenance writes the same domain ontomap as object types without replacing either half. */
class OntologyInterfaceServiceImplTest {
    private static final String RULE = """
        {
          "datasetdesc":"",
          "classlist":["Device","Site"],
          "relationship_rule":{
            "owns":{"fromclass":"Device","toclass":"Site","desc":"owns","fromField":"site_id","toField":"id"},
            "site_devices":{"fromclass":"Site","toclass":"Device","desc":"devices","fromField":"id","toField":"site_id"}
          },
          "classDef":[
            {"className":"Device","showName":"Device","classDesc":"","attrs":[
              {"name":"id","showName":"id","type":"varchar","enable":true,"primaryKey":true},
              {"name":"name","showName":"Name","type":"varchar","enable":true},
              {"name":"code","showName":"Code","type":"varchar","enable":true},
              {"name":"site_id","showName":"Site","type":"varchar","enable":true}
            ]},
            {"className":"Site","showName":"Site","classDesc":"","attrs":[
              {"name":"id","showName":"id","type":"varchar","enable":true,"primaryKey":true},
              {"name":"name","showName":"Name","type":"varchar","enable":true}
            ]}
          ]
        }
        """;

    private final JSONRuleDao jsonRuleDao = mock(JSONRuleDao.class);
    private final LangService langService = mock(LangService.class);
    private final CoreAssetProductReferences products = mock(CoreAssetProductReferences.class);
    private final AuditLogDao auditLogDao = mock(AuditLogDao.class);
    private final User user = mock(User.class);
    private final ActionService actionService = mock(ActionService.class);
    private final AdminServiceImpl admin = new AdminServiceImpl();
    private final OntologyInterfaceServiceImpl interfaces = new OntologyInterfaceServiceImpl();
    private final OntologyModelServiceImpl model = new OntologyModelServiceImpl();
    private JSONObject stored;

    @BeforeEach
    void wire() {
        stored = JSON.parseObject(RULE);
        when(user.getDomainId()).thenReturn("d1");
        when(user.getId()).thenReturn("u1");
        when(user.getUserName()).thenReturn("User");
        when(langService.get(any(), anyString())).thenAnswer(call -> call.getArgument(1));
        when(jsonRuleDao.query("d1")).thenAnswer(call -> JSON.parseObject(stored.toJSONString()));
        when(jsonRuleDao.query("other")).thenReturn(null);
        org.mockito.Mockito.doAnswer(call -> {
            stored = JSON.parseObject(JSON.toJSONString(call.getArgument(0)));
            return null;
        }).when(jsonRuleDao).save(any(), eq("d1"));

        BusinessConfig config = new BusinessConfig();
        config.setDataAdapter("postgresql");
        config.setLang("en");
        BusinessConfigService configService = mock(BusinessConfigService.class);
        when(configService.get("d1")).thenReturn(config);
        DataAdapter adapter = mock(DataAdapter.class);
        when(adapter.supportsInterfaceReads()).thenReturn(true);
        DataAdapterProvider provider = mock(DataAdapterProvider.class);
        when(provider.requiresJoinFields()).thenReturn(true);
        when(provider.supportsInterfaceReads()).thenReturn(true);
        DataAdapterRegistry registry = mock(DataAdapterRegistry.class);
        when(registry.create(eq(config), any())).thenReturn(adapter);
        when(registry.provider("postgresql")).thenReturn(provider);

        ReflectionTestUtils.setField(admin, "jsonRuleDao", jsonRuleDao);
        ReflectionTestUtils.setField(admin, "businessConfigService", configService);
        ReflectionTestUtils.setField(admin, "dataAdapterRegistry", registry);
        ReflectionTestUtils.setField(admin, "langService", langService);
        ReflectionTestUtils.setField(admin, "auditLogDao", auditLogDao);
        ReflectionTestUtils.setField(interfaces, "adminService", admin);
        ReflectionTestUtils.setField(interfaces, "langService", langService);
        ReflectionTestUtils.setField(interfaces, "productReferences", products);
        ReflectionTestUtils.setField(interfaces, "actionService", actionService);
        ReflectionTestUtils.setField(model, "adminService", admin);
        ReflectionTestUtils.setField(model, "dataAdapterRegistry", registry);
        ReflectionTestUtils.setField(model, "businessConfigService", configService);
        ReflectionTestUtils.setField(model, "langService", langService);
        ReflectionTestUtils.setField(model, "productReferences", products);
        ReflectionTestUtils.setField(model, "auditLogDao", auditLogDao);
        when(products.find(eq(user), eq(Asset.INTERFACE), anyString())).thenReturn(References.EMPTY);
        when(products.find(eq(user), eq(Asset.OBJECT_TYPE), anyString())).thenReturn(References.EMPTY);
    }

    @Test
    void interfaceAndObjectTypeMaintenancePreserveOneSharedOntoMap() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "Shared facility contract", "name", "Name", "varchar", true), user, "en");
        interfaces.createInterfaceAttribute(new InterfaceAttributeCreate(
                "Facility", "code", "Code", "varchar", true, "Facility code"), user, "en");
        interfaces.createInterfaceRelationship(new InterfaceRelationshipCreate(
                "Facility", "hasSite", "class", "Site", "one", true, "Facility site"), user, "en");

        assertEquals(2, interfaces.interfaceAttributes("Facility", "d1", "en").size());
        assertEquals(1, interfaces.interfaceRelationships("Facility", "d1", "en").size());
        assertTrue(stored.containsKey("classDef"));
        assertTrue(stored.containsKey("relationship_rule"));
        assertTrue(stored.containsKey("interfaceDefs"));
        assertTrue(stored.getJSONArray("classlist").containsAll(List.of("Device", "Site")));

        interfaces.createInterfaceImplementation(new InterfaceImplementationInput(
                "Facility", "Device",
                Map.of("name", "name", "code", "code"),
                Map.of("hasSite", new InterfaceRelationshipMapping("owns", ""))), user, "en");

        var def = OntologyInterfaceRegistry.definition(stored, "Facility");
        var impl = OntologyInterfaceRegistry.implementation(stored, "Facility", "Device");
        assertNotNull(def);
        assertNotNull(impl);
        assertEquals("owns", ((Map<?, ?>) ((Map<?, ?>) impl.get("relationships")).get("hasSite")).get("relation"));
        assertEquals("Site", ((Map<?, ?>) ((Map<?, ?>) impl.get("relationships")).get("hasSite")).get("targetClass"));

        model.updateObjectType("Device", new ObjectTypeUpdate("Device Updated", "Updated in object page"), user, "en");
        assertEquals("Device Updated", stored.getJSONArray("classDef").getJSONObject(0).getString("showName"));
        assertNotNull(OntologyInterfaceRegistry.definition(stored, "Facility"));
        assertNotNull(OntologyInterfaceRegistry.implementation(stored, "Facility", "Device"));

        interfaces.updateInterface("Facility", new InterfaceUpdate("Facility Updated", "Updated in Interface page"),
                user, "en");
        assertEquals("Device Updated", stored.getJSONArray("classDef").getJSONObject(0).getString("showName"));
        assertEquals("Facility Updated", OntologyInterfaceRegistry.definition(stored, "Facility").get("showName"));
        assertTrue(stored.getJSONObject("relationship_rule").containsKey("owns"));
    }

    @Test
    void deletingAClassUsedByAnInterfaceIsRejectedWithoutChangingTheStoredMap() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        interfaces.createInterfaceImplementation(new InterfaceImplementationInput(
                "Facility", "Device", Map.of("name", "name"), Map.of()), user, "en");
        String before = stored.toJSONString();

        IllegalArgumentException refused = assertThrows(IllegalArgumentException.class,
                () -> model.deleteObjectType("Device", user, "en"));

        assertTrue(refused.getMessage().contains("Unknown Interface implementation class"));
        assertEquals(before, stored.toJSONString());
    }

    @Test
    void implementationFormExposesCompatibleAttributeAndRelationshipMappings() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        interfaces.createInterfaceRelationship(new InterfaceRelationshipCreate(
                "Facility", "hasSite", "class", "Site", "one", true, ""), user, "en");

        var form = interfaces.interfaceImplementationForm(new FormRequest(
                new FormTarget("draft", null, null),
                Map.of("interfaceName", "Facility", "className", "Device"),
                "/className"), "d1", "en");

        var className = form.fields().stream()
                .filter(field -> "/className".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("Admin.interface.implementationClass", className.path("label").asText());
        assertEquals("select", className.path("control").path("kind").asText());
        var createInterfaceName = form.fields().stream()
                .filter(field -> "/interfaceName".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("hidden", createInterfaceName.path("control").path("kind").asText());
        var classOption = className.path("control").path("options").get(0);
        assertTrue(classOption.has("description"));
        assertTrue(classOption.has("disabledReason"));
        var attribute = form.fields().stream()
                .filter(field -> "/attr__name".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertTrue(attribute.path("control").path("options").get(0).has("description"));
        assertTrue(attribute.path("control").path("options").get(0).has("disabledReason"));
        var relationship = form.fields().stream()
                .filter(field -> "/rel__hasSite".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        var relationshipOption = relationship.path("control").path("options").get(0);
        assertEquals("owns", relationshipOption.path("value").asText());
        assertTrue(relationshipOption.has("description"));
        assertTrue(relationshipOption.has("disabledReason"));
        assertEquals("Device", form.values().get("className"));
    }

    @Test
    void existingImplementationFormHidesContextFieldsAndShowsRelationshipMappings() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        interfaces.createInterfaceRelationship(new InterfaceRelationshipCreate(
                "Facility", "hasSite", "class", "Site", "one", true, "Facility site"), user, "en");
        interfaces.createInterfaceImplementation(new InterfaceImplementationInput(
                "Facility", "Device", Map.of("name", "name"),
                Map.of("hasSite", new InterfaceRelationshipMapping("owns", "")), Map.of()), user, "en");

        var form = interfaces.interfaceImplementationForm(new FormRequest(
                new FormTarget("object", null, "[\"Facility\",\"Device\"]"), Map.of(), null), "d1", "en");
        var interfaceField = form.fields().stream()
                .filter(field -> "/interfaceName".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        var classField = form.fields().stream()
                .filter(field -> "/className".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        var relationshipField = form.fields().stream()
                .filter(field -> "/rel__hasSite".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("hidden", interfaceField.path("control").path("kind").asText());
        assertEquals("hidden", classField.path("control").path("kind").asText());
        assertEquals("Admin.interface.relationshipMapping", relationshipField.path("label").asText());
        assertEquals("select", relationshipField.path("control").path("kind").asText());
        assertEquals("owns", form.values().get("rel__hasSite"));
        var ownsOption = relationshipField.path("control").path("options").get(0);
        assertEquals("owns", ownsOption.path("value").asText());
        assertTrue(ownsOption.path("label").asText().contains("owns"));
        assertTrue(form.fields().stream().anyMatch(field -> "/attr__name".equals(field.path("path").asText())));
    }

    @Test
    void interfaceFormsUseTheInterfaceNameLabel() {
        var create = interfaces.interfaceForm(new FormRequest(
                new FormTarget("draft", null, null), Map.of(), null), "d1", "en");
        var createName = create.fields().stream()
                .filter(field -> "/name".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("Admin.interface.name", createName.path("label").asText());

        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        var edit = interfaces.interfaceForm(new FormRequest(
                new FormTarget("object", null, "Facility"), Map.of(), null), "d1", "en");
        var editName = edit.fields().stream()
                .filter(field -> "/name".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("Admin.interface.name", editName.path("label").asText());
    }

    @Test
    void attributeFormsUseTheAttributeNameLabel() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        var create = interfaces.interfaceAttributeForm(new FormRequest(
                new FormTarget("draft", null, null), Map.of("interfaceName", "Facility"), null), "d1", "en");
        var createName = create.fields().stream()
                .filter(field -> "/name".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("Admin.interface.attributeName", createName.path("label").asText());

        var edit = interfaces.interfaceAttributeForm(new FormRequest(
                new FormTarget("object", null, "[\"Facility\",\"name\"]"), Map.of(), null), "d1", "en");
        var editName = edit.fields().stream()
                .filter(field -> "/name".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("Admin.interface.attributeName", editName.path("label").asText());
    }

    @Test
    void relationshipFormOptionsCarryTheCompletePlatformSelectShape() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");

        var form = interfaces.interfaceRelationshipForm(new FormRequest(
                new FormTarget("draft", null, null),
                Map.of("interfaceName", "Facility"), null), "d1", "en");

        var targetName = form.fields().stream()
                .filter(field -> "/targetName".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        var options = targetName.path("control").path("options");
        assertTrue(options.isArray() && !options.isEmpty());
        for (var option : options) {
            assertTrue(option.has("description"));
            assertTrue(option.has("disabled"));
            assertTrue(option.has("disabledReason"));
        }
    }

    @Test
    void interfaceRelationshipFormSelectsAndPreservesDirection() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        var create = interfaces.interfaceRelationshipForm(new FormRequest(
                new FormTarget("draft", null, null),
                Map.of("interfaceName", "Facility"), null), "d1", "en");
        var createDirection = create.fields().stream()
                .filter(field -> "/direction".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("outgoing", create.values().get("direction"));
        assertEquals("select", createDirection.path("control").path("kind").asText());
        assertEquals(List.of("outgoing", "incoming"),
                createDirection.path("control").path("options").findValuesAsText("value"));

        var saved = interfaces.createInterfaceRelationship(new InterfaceRelationshipCreate(
                "Facility", "hasSite", "class", "Site", "one", false, "", "incoming"), user, "en");
        assertEquals("incoming", saved.direction());
        var edit = interfaces.interfaceRelationshipForm(new FormRequest(
                new FormTarget("object", null, "[\"Facility\",\"hasSite\"]"), Map.of(), null), "d1", "en");
        var editDirection = edit.fields().stream()
                .filter(field -> "/direction".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertEquals("incoming", edit.values().get("direction"));
        assertTrue(!editDirection.path("readOnly").asBoolean());
    }

    @Test
    void incomingRelationshipMapsConcreteRelationEndingAtImplementationClass() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        interfaces.createInterfaceRelationship(new InterfaceRelationshipCreate(
                "Facility", "hasSite", "class", "Site", "one", true, "", "incoming"), user, "en");
        interfaces.createInterfaceImplementation(new InterfaceImplementationInput(
                "Facility", "Device", Map.of("name", "name"),
                Map.of("hasSite", new InterfaceRelationshipMapping("site_devices", "")), Map.of()), user, "en");

        var implementation = OntologyInterfaceRegistry.implementation(stored, "Facility", "Device");
        var mapping = OntologyInterfaceRegistry.relationshipMapping(implementation, "hasSite");
        assertEquals("site_devices", mapping.get("relation"));
        assertEquals("Site", mapping.get("targetClass"));

        var form = interfaces.interfaceImplementationForm(new FormRequest(
                new FormTarget("object", null, "[\"Facility\",\"Device\"]"), Map.of(), null), "d1", "en");
        var relationship = form.fields().stream()
                .filter(field -> "/rel__hasSite".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        var values = relationship.path("control").path("options").findValuesAsText("value");
        assertEquals(List.of("site_devices"), values);
        assertEquals("site_devices", form.values().get("rel__hasSite"));

        var edit = interfaces.interfaceRelationshipForm(new FormRequest(
                new FormTarget("object", null, "[\"Facility\",\"hasSite\"]"), Map.of(), null), "d1", "en");
        var direction = edit.fields().stream()
                .filter(field -> "/direction".equals(field.path("path").asText()))
                .findFirst()
                .orElseThrow();
        assertTrue(direction.path("readOnly").asBoolean());
        assertThrows(OntologyModelException.class, () -> interfaces.updateInterfaceRelationship(
                new InterfaceRelationshipUpdate("Facility", "hasSite", "one", true, "", "outgoing"), user, "en"));
        assertEquals("incoming", OntologyInterfaceRegistry.relationshipDirection(
                OntologyInterfaceRegistry.relationshipContract(
                        OntologyInterfaceRegistry.definition(stored, "Facility"), "hasSite")));
    }

    @Test
    void actionContractMustStartWithObjectKeyAndMapsToCompatibleConcreteAction() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        assertThrows(OntologyModelException.class, () -> interfaces.createInterfaceAction(
                new InterfaceActionCreate("Facility", "ensureSite", "", true,
                        List.of(new InterfaceActionParameter("siteId", "TYPE_STRING", ""),
                                new InterfaceActionParameter("objectKey", "TYPE_STRING", "")), ""),
                user, "en"));

        interfaces.createInterfaceAction(new InterfaceActionCreate(
                "Facility", "ensureSite", "Ensure site", true,
                List.of(new InterfaceActionParameter("objectKey", "TYPE_STRING", "Object key, nullable"),
                        new InterfaceActionParameter("siteId", "TYPE_STRING", "Target site")), ""),
                user, "en");
        Action action = concreteAction("act-site", Parameter.TYPE_STRING, Parameter.TYPE_STRING);
        when(actionService.queryById("act-site")).thenReturn(action);

        var implementation = interfaces.createInterfaceImplementation(new InterfaceImplementationInput(
                "Facility", "Device", Map.of("name", "name"), Map.of(),
                Map.of("ensureSite", "act-site")), user, "en");

        assertEquals(1, implementation.actionMappingCount());
        assertEquals("act-site", OntologyInterfaceRegistry.actionMapping(
                OntologyInterfaceRegistry.implementation(stored, "Facility", "Device"), "ensureSite"));
        assertEquals(1, interfaces.interfaceActions("Facility", "d1", "en").size());
        assertEquals(1, interfaces.interfaceView("Facility", "d1", "en").actionCount());
    }

    @Test
    void implementationRejectsActionWithDifferentParameterShape() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        interfaces.createInterfaceAction(new InterfaceActionCreate(
                "Facility", "ensureSite", "Ensure site", true,
                List.of(new InterfaceActionParameter("objectKey", "TYPE_STRING", ""),
                        new InterfaceActionParameter("siteId", "TYPE_STRING", "")), ""),
                user, "en");
        when(actionService.queryById("act-number")).thenReturn(
                concreteAction("act-number", Parameter.TYPE_STRING, Parameter.TYPE_NUMBER));

        var error = assertThrows(OntologyModelException.class,
                () -> interfaces.createInterfaceImplementation(new InterfaceImplementationInput(
                        "Facility", "Device", Map.of("name", "name"), Map.of(),
                        Map.of("ensureSite", "act-number")), user, "en"));

        assertTrue(error.getMessage().contains("Admin.interface.actionParametersMismatch"));
        assertEquals(null, OntologyInterfaceRegistry.implementation(stored, "Facility", "Device"));
    }

    @Test
    void actionUpdateRejectsIncompatibleMappedActionAndRequiredMappingMustExist() {
        interfaces.createInterface(new InterfaceCreate(
                "Facility", "Facility", "", "name", "Name", "varchar", true), user, "en");
        interfaces.createInterfaceAction(new InterfaceActionCreate(
                "Facility", "ensureSite", "Ensure site", false,
                List.of(new InterfaceActionParameter("objectKey", "TYPE_STRING", ""),
                        new InterfaceActionParameter("siteId", "TYPE_STRING", "")), ""),
                user, "en");
        interfaces.createInterfaceImplementation(new InterfaceImplementationInput(
                "Facility", "Device", Map.of("name", "name"), Map.of()), user, "en");

        assertThrows(OntologyModelException.class, () -> interfaces.updateInterfaceAction(
                new InterfaceActionUpdate("Facility", "ensureSite", "Ensure site", true,
                        List.of(new InterfaceActionParameter("objectKey", "TYPE_STRING", ""),
                                new InterfaceActionParameter("siteId", "TYPE_STRING", "")), ""),
                user, "en"));
        assertThrows(OntologyModelException.class, () -> interfaces.createInterfaceAction(
                new InterfaceActionCreate("Facility", "other", "", true,
                        List.of(new InterfaceActionParameter("objectKey", "TYPE_STRING", "")), ""),
                user, "en"));
    }

    private static Action concreteAction(String id, String objectKeyType, String secondType) {
        Action action = new Action();
        action.setId(id);
        action.setName(id);
        action.setDomainId("d1");
        action.setStatus(Action.STATUS_PUBLISHED);
        action.setApprovalMode(Action.APPROVAL_AUTO);
        Function function = new Function();
        function.setOperation(Function.OPERATION_WRITE);
        Parameter key = new Parameter();
        key.setName("objectKey");
        key.setType(objectKeyType);
        Parameter second = new Parameter();
        second.setName("siteId");
        second.setType(secondType);
        function.setParameters(List.of(key, second));
        action.setFunction(function);
        return action;
    }
}
