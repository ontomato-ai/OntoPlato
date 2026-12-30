package io.ontomato.dataengine.controller;

import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.regex.Pattern;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.networknt.schema.JsonSchemaFactory;
import com.networknt.schema.SpecVersion;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Product;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.References;
import io.ontomato.dataengine.service.FormFields;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OntologyDataService;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.OntologyModelService.AttributeCreate;
import io.ontomato.dataengine.service.OntologyModelService.AttributeOption;
import io.ontomato.dataengine.service.OntologyModelService.AttributeUpdate;
import io.ontomato.dataengine.service.OntologyModelService.AttributeView;
import io.ontomato.dataengine.service.OntologyModelService.ClassDeletion;
import io.ontomato.dataengine.service.OntologyModelService.FormDescription;
import io.ontomato.dataengine.service.OntologyModelService.FormRequest;
import io.ontomato.dataengine.service.OntologyModelService.FormSave;
import io.ontomato.dataengine.service.OntologyModelService.FormTarget;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeCreate;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeUpdate;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeView;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipCreate;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipUpdate;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipView;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.util.SpringBeanUtil;

/**
 * The HTTP boundary binds the request body with Jackson into the request records and answers refusals with the
 * platform's {@code {error, correlationId}} shape, including the per-field list of a 422.
 */
class OntologyModelControllerTest {

	private static final String DOMAIN = "model-test-domain";
	private final OntologyModelController controller =
			new OntologyModelController(new AgentExecutionScope(mock(OntologyAgentAccess.class)));
	private final OntologyModelService service = mock(OntologyModelService.class);
	private final CoreAssetProductReferences products = mock(CoreAssetProductReferences.class);
	private final User user = mock(User.class);

	@BeforeEach
	void wire() {
		SaTokenIdentityService identityService = mock(SaTokenIdentityService.class);
		when(identityService.getCurrentUser()).thenReturn(user);
		when(user.getDomainId()).thenReturn(DOMAIN);
		GenericApplicationContext context = new GenericApplicationContext();
		context.registerBean(SaTokenIdentityService.class, () -> identityService);
		context.refresh();
		new SpringBeanUtil().setApplicationContext(context);
		ReflectionTestUtils.setField(controller, "identityService", identityService);
		ReflectionTestUtils.setField(controller, "service", service);
	}

	@Test
	void aCreateBodyReachesTheOwnerAsItsRecordAndAnswersCreated() throws Exception {
		when(service.createObjectType(any(), eq(user), eq("en"))).thenReturn(
				new ObjectTypeView("Pump", "Pump", "", 1, 0, 0, Map.of("status", "ok", "name", "pump_no"),
						List.of("pump_no")));

		var response = mvc().perform(post("/ontology/model/object-type/create")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"className":"Pump","primaryKeyName":"pump_no","showName":"Pump","classDesc":""}
						"""))
				.andExpect(status().isCreated()).andReturn().getResponse();

		var body = JSON.parseObject(response.getContentAsString());
		assertEquals("Pump", body.getString("className"));
		assertEquals("ok", body.getJSONObject("primaryKey").getString("status"));
		var bound = ArgumentCaptor.forClass(ObjectTypeCreate.class);
		verify(service).createObjectType(bound.capture(), eq(user), eq("en"));
		assertEquals(List.of("Pump", "pump_no", "Pump", ""),
				List.of(bound.getValue().className(), bound.getValue().primaryKeyName(),
						bound.getValue().showName(), bound.getValue().classDesc()));
	}

	@Test
	void anInvalidBodyAnswers422WithTheFieldList() throws Exception {
		when(service.createObjectType(any(), eq(user), eq("en")))
				.thenThrow(OntologyModelException.validation(
						List.of(FormFields.error("/values/showName", "required", "A display name is required"),
								FormFields.error("/values/primaryKeyName", "invalid_format", "Invalid attribute format")),
						"Some fields are invalid"));

		var response = mvc().perform(post("/ontology/model/object-type/create")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"className":"Pump","primaryKeyName":"1bad","showName":"","classDesc":""}
						"""))
				.andExpect(status().isUnprocessableEntity()).andReturn().getResponse();

		var body = JSON.parseObject(response.getContentAsString());
		assertNotNull(body.getString("correlationId"));
		var error = body.getJSONObject("error");
		assertEquals("FIELD_VALIDATION_FAILED", error.getString("code"));
		var fields = error.getJSONArray("fields");
		assertEquals(List.of("/values/showName", "/values/primaryKeyName"),
				fields.stream().map(field -> ((com.alibaba.fastjson2.JSONObject) field).getString("field")).toList());
		assertEquals(List.of("required", "invalid_format"),
				fields.stream().map(field -> ((com.alibaba.fastjson2.JSONObject) field).getString("code")).toList());
		assertEquals("A display name is required",
				fields.getJSONObject(0).getString("message"));
	}

	@Test
	void interfaceTypesExposeTheTypeShapeAndImplementationsWithoutMethods() {
		AdminService admin = mock(AdminService.class);
		ReflectionTestUtils.setField(controller, "adminService", admin);
		when(admin.getJSONRule(DOMAIN)).thenReturn(JSON.parseObject("""
				{
				  "classDef": [{"className": "airport", "attrs": [{"name": "name", "type": "varchar"}]}],
				  "relationship_rule": {},
				  "interfaceDefs": [{
				    "name": "Facility",
				    "showName": "Facility",
				    "desc": "Facility contract",
				    "attrs": [{"name": "name", "type": "varchar"}],
				    "relationships": []
				  }],
				  "interfaceImplementations": [{
				    "interface": "Facility", "className": "airport", "attributes": {"name": "name"}
				  }]
				}
				"""));

		List<Map<String, Object>> interfaces = controller.interfaceTypes("en", null);

		assertEquals(1, interfaces.size());
		assertEquals("Facility", interfaces.get(0).get("name"));
		assertFalse(interfaces.get(0).containsKey("methods"));
		assertEquals(List.of(), interfaces.get(0).get("actionDefs"));
		assertEquals(List.of("airport"), interfaces.get(0).get("implementations"));
	}

	@Test
	void interfaceTypesRestrictImplementationsToAgentClassScope() {
		OntologyAgentAccess agentAccess = mock(OntologyAgentAccess.class);
		OntologyModelController scopedController = new OntologyModelController(new AgentExecutionScope(agentAccess));
		AdminService admin = mock(AdminService.class);
		ReflectionTestUtils.setField(scopedController, "adminService", admin);
		var scopedUser = new io.ontomato.dataengine.service.QueryAccessService.GrantUser("exec-user", DOMAIN);
		var permission = new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission();
		permission.setFullData(true);
		when(user.getId()).thenReturn("exec-user");
		when(agentAccess.scopedQuery(any(), eq("11111111-1111-1111-1111-111111111111"))).thenReturn(
				new io.ontomato.dataengine.service.QueryAccessService.Access(
						scopedUser, permission, null, null, System.currentTimeMillis() + 60_000, List.of("airport"))
						.withExecution("exec-user", "exec-user"));
		when(admin.getJSONRule(DOMAIN)).thenReturn(JSON.parseObject("""
				{
				  "classDef": [
				    {"className": "airport", "attrs": [{"name": "name", "type": "varchar"}]},
				    {"className": "secret_site", "attrs": [{"name": "name", "type": "varchar"}]}
				  ],
				  "relationship_rule": {},
				  "interfaceDefs": [
				    {"name": "Facility", "showName": "Facility", "desc": "", "attrs": [], "relationships": [], "actionDefs": []},
				    {"name": "SecretOnly", "showName": "SecretOnly", "desc": "", "attrs": [], "relationships": [], "actionDefs": []}
				  ],
				  "interfaceImplementations": [
				    {"interface": "Facility", "className": "airport", "attributes": {}},
				    {"interface": "Facility", "className": "secret_site", "attributes": {}},
				    {"interface": "SecretOnly", "className": "secret_site", "attributes": {}}
				  ]
				}
				"""));
		var request = new org.springframework.mock.web.MockHttpServletRequest();
		request.addHeader("X-Ontomato-Retrieval-Caller-Id", "11111111-1111-1111-1111-111111111111");

		List<Map<String, Object>> interfaces = scopedController.interfaceTypes("en", request);

		assertEquals(1, interfaces.size());
		assertEquals("Facility", interfaces.get(0).get("name"));
		assertEquals(List.of("airport"), interfaces.get(0).get("implementations"));
	}

	@Test
	void aMissingObjectTypeAnswers404WithItsCode() throws Exception {
		when(service.objectType("Missing", DOMAIN, "en")).thenThrow(
				OntologyModelException.notFound("OBJECT_TYPE_NOT_FOUND", "Class not found"));

		var response = mvc().perform(get("/ontology/model/object-type")
				.param("className", "Missing")
				.header("Accept-Language", "en"))
				.andExpect(status().isNotFound()).andReturn().getResponse();

		var error = JSON.parseObject(response.getContentAsString()).getJSONObject("error");
		assertEquals("OBJECT_TYPE_NOT_FOUND", error.getString("code"));
		assertEquals("Class not found", error.getString("message"));
	}

	@Test
	void anUngrantedReaderIsRefusedWithForbiddenAndTheFieldLabelsAnswerInTheReadersLanguage() throws Exception {
		when(service.objectTypes(DOMAIN, "en")).thenThrow(new org.springframework.web.server.ResponseStatusException(
				org.springframework.http.HttpStatus.FORBIDDEN, "Operation permission is required: /ontology/model/object-types"));
		var refused = mvc().perform(get("/ontology/model/object-types").header("Accept-Language", "en"))
				.andExpect(status().isForbidden()).andReturn().getResponse();
		assertEquals("FORBIDDEN", JSON.parseObject(refused.getContentAsString()).getJSONObject("error").getString("code"));

		when(service.fieldLabels("zh-CN")).thenReturn(new OntologyModelService.FieldLabels(
				Map.of("className", "API 名"), Map.of("name", "属性名"), Map.of("desc", "关系描述")));
		var labels = JSON.parseObject(mvc().perform(get("/ontology/model/field-labels").header("Accept-Language", "zh-CN"))
				.andExpect(status().isOk()).andReturn().getResponse().getContentAsString(java.nio.charset.StandardCharsets.UTF_8));
		assertEquals("API 名", labels.getJSONObject("objectType").getString("className"));
		assertEquals("关系描述", labels.getJSONObject("relationship").getString("desc"));
	}

	@Test
	void aStoredModelThatBreaksThePrimaryKeyRuleAnswers409WithTheReason() throws Exception {
		when(service.updateObjectType(eq("Pump"), any(), eq(user), eq(null))).thenThrow(
				new IllegalArgumentException("Class [Legacy] must have exactly one attribute marked primaryKey=true, but found 0"));

		var response = mvc().perform(post("/ontology/model/object-type/update")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"className":"Pump","showName":"Pump","classDesc":""}
						"""))
				.andExpect(status().isConflict()).andReturn().getResponse();

		var error = JSON.parseObject(response.getContentAsString()).getJSONObject("error");
		assertEquals("MODEL_INVALID", error.getString("code"));
		assertEquals("Class [Legacy] must have exactly one attribute marked primaryKey=true, but found 0",
				error.getString("message"));
	}

	@Test
	void updatesAndDeletionsBindTheirPathAndBody() throws Exception {
		when(service.updateObjectType(eq("Device"), any(), eq(user), eq("en"))).thenReturn(
				new ObjectTypeView("Device", "Devices", "A device", 1, 0, 0, Map.of("status", "ok", "name", "id"),
						List.of("id")));
		when(service.deleteObjectType("Device", user, "en")).thenReturn(new ClassDeletion(List.of("owns")));

		var update = mvc().perform(post("/ontology/model/object-type/update")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("{\"className\":\"Device\",\"showName\":\"Devices\",\"classDesc\":\"A device\"}"))
				.andExpect(status().isOk()).andReturn().getResponse();
		assertEquals("Devices", JSON.parseObject(update.getContentAsString()).getString("showName"));
		verify(service).updateObjectType(eq("Device"), eq(new ObjectTypeUpdate("Devices", "A device")), eq(user),
				eq("en"));

		var deleted = mvc().perform(post("/ontology/model/object-type/delete")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("{\"className\":\"Device\"}"))
				.andExpect(status().isOk()).andReturn().getResponse();
		assertEquals(List.of("owns"), JSON.parseObject(deleted.getContentAsString()).getJSONArray("relationships").stream().toList());
	}

	@Test
	void anAttributeUpdateBodyIsBoundAsItsRecord() throws Exception {
		when(service.updateAttribute(eq("Device"), eq("site_id"), any(), eq(user), eq("en")))
				.thenReturn(new OntologyModelService.AttributeView("Device", "site_id", "Site", "varchar", "", true,
						true, true));

		mvc().perform(post("/ontology/model/attribute/update")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("{\"className\":\"Device\",\"name\":\"site_id\",\"showName\":\"Site\","
						+ "\"attrDesc\":\"\",\"enable\":true,\"businessKey\":true,\"primaryKey\":true}"))
				.andExpect(status().isOk());

		verify(service).updateAttribute(eq("Device"), eq("site_id"),
				eq(new AttributeUpdate("Site", "", true, true, true)), eq(user), eq("en"));
	}

	@Test
	void aFormRequestBindsThroughTheRealConverterAndAnswersItsDescription() throws Exception {
		when(service.objectTypeForm(any(), eq(DOMAIN), eq("en"))).thenReturn(new FormDescription(
				List.of(object("path", "/className", "label", "API name", "control", object("kind", "text"),
						"valueSchema", object("type", "string"), "required", true, "readOnly", true)),
				Map.of("className", "Device"),
				new FormSave("POST", "/ontology/model/object-type/update", object("type", "object"))));

		var response = mvc().perform(post("/ontology/model/object-type/form")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"target":{"kind":"object","objectType":"platform:ObjectType","primaryKey":"Device"},
						"values":{"className":"Device","showName":"Devices","nested":{"a":1}},"changedField":null}
						"""))
				.andExpect(status().isOk()).andReturn().getResponse();

		var body = JSON.parseObject(response.getContentAsString());
		assertEquals("/className", body.getJSONArray("fields").getJSONObject(0).getString("path"));
		assertEquals("Device", body.getJSONObject("values").getString("className"));
		assertFalse(body.containsKey("revision"));
		// The real converter binds the nested objects of the body as Maps, never as fastjson objects.
		var bound = ArgumentCaptor.forClass(FormRequest.class);
		verify(service).objectTypeForm(bound.capture(), eq(DOMAIN), eq("en"));
		assertEquals(new FormTarget("object", "platform:ObjectType", "Device"), bound.getValue().target());
		assertTrue(bound.getValue().values().get("nested") instanceof Map);
		assertEquals(Map.of("className", "Device", "showName", "Devices", "nested", Map.of("a", 1)),
				bound.getValue().values());
	}

	@Test
	void anUncheckedFormDraftAnswers422AndABrokenOneAnswers400() throws Exception {
		when(service.attributeForm(any(), eq(DOMAIN), eq(null))).thenThrow(OntologyModelException.validation(
				List.of(FormFields.error("/values/showName", "required", "A display name is required")),
				"Some fields are invalid"));

		var response = mvc().perform(post("/ontology/model/attribute/form")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"target":{"kind":"draft"},"values":{"showName":""},"changedField":null}
						"""))
				.andExpect(status().isUnprocessableEntity()).andReturn().getResponse();
		var fields = JSON.parseObject(response.getContentAsString()).getJSONObject("error").getJSONArray("fields");
		assertEquals("/values/showName", fields.getJSONObject(0).getString("field"));

		when(service.attributeForm(any(), eq(DOMAIN), eq(null))).thenThrow(
				new OntologyModelException(400, "INVALID_REQUEST", "Invalid request", Map.of()));
		mvc().perform(post("/ontology/model/attribute/form")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"target":{"kind":"draft"},"values":{"className":5},"changedField":null}
						"""))
				.andExpect(status().isBadRequest());
	}

	@Test
	void inlineFormModeRoutesToInlineOwnerMethods() throws Exception {
		when(service.objectTypeInlineForm(any(), eq(DOMAIN), eq("en"))).thenReturn(new FormDescription(
				List.of(object("path", "/showName", "label", "Display name", "control", object("kind", "text"),
						"valueSchema", object("type", "string"), "required", false, "readOnly", false,
						"submitOn", "blur")),
				Map.of("className", "Device", "showName", "Device"),
				new FormSave("POST", "/ontology/model/object-type/update", object("type", "object"))));
		when(service.attributeInlineForm(any(), eq(DOMAIN), eq("en"))).thenReturn(new FormDescription(
				List.of(object("path", "/enable", "label", "Enabled", "control", object("kind", "switch"),
						"valueSchema", object("type", "boolean"), "required", false, "readOnly", false,
						"submitOn", "change")),
				Map.of("className", "Device", "name", "site_id", "enable", true),
				new FormSave("POST", "/ontology/model/attribute/update", object("type", "object"))));

		var objectResponse = mvc().perform(post("/ontology/model/object-type/form")
				.param("mode", "inline")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"target":{"kind":"object","objectType":"platform:ObjectType","primaryKey":"Device"},
						"values":null,"changedField":null}
						"""))
				.andExpect(status().isOk()).andReturn().getResponse();
		assertEquals("blur", JSON.parseObject(objectResponse.getContentAsString())
				.getJSONArray("fields").getJSONObject(0).getString("submitOn"));
		verify(service).objectTypeInlineForm(any(), eq(DOMAIN), eq("en"));

		var attrResponse = mvc().perform(post("/ontology/model/attribute/form")
				.param("mode", "inline")
				.header("Accept-Language", "en")
				.contentType(MediaType.APPLICATION_JSON)
				.content("""
						{"target":{"kind":"object","objectType":"platform:Attribute","primaryKey":"[\\"Device\\",\\"site_id\\"]"},
						"values":null,"changedField":null}
						"""))
				.andExpect(status().isOk()).andReturn().getResponse();
		assertEquals("change", JSON.parseObject(attrResponse.getContentAsString())
				.getJSONArray("fields").getJSONObject(0).getString("submitOn"));
		verify(service).attributeInlineForm(any(), eq(DOMAIN), eq("en"));
	}

	@Test
	void panelAttributeSaveKeepsUnsubmittedValuesAndConfirmsOnlyAnActualReplacement() throws Exception {
		var oldKey = new AttributeView("Device", "id", "ID", "int", "", true, false, true);
		var selected = new AttributeView("Device", "size", "Size", "int", "Stored description", true, false, false,
				List.of(new AttributeOption(1, "Small", null)));
		when(service.attributes("Device", DOMAIN, "en")).thenReturn(List.of(oldKey, selected));
		when(service.objectType("Device", DOMAIN, "en"))
				.thenReturn(new ObjectTypeView("Device", "Device display", "", 2, 0, 1, Map.of(), List.of()));
		when(service.updateAttribute(eq("Device"), eq("size"), any(), eq(user), eq("en"))).thenReturn(selected);
		var access = mock(ManagementRequestAccess.class);
		var target = object("kind", "object", "objectType", "platform:Attribute", "primaryKey", "[\"Device\",\"size\"]");
		var ordinaryEdit = object("target", target, "input", object(
				"values", object("showName", "Large", "primaryKey", true, "options", List.of()),
				"submittedFields", List.of("/showName")));
		assertTrue(panel(access, "platform:Attribute.save/impact", object("calls", List.of(ordinaryEdit)), 200).get("data").isNull());
		verify(access, never()).require(OntologyModelController.Operations.READ);
		var saved = panel(access, "platform:Attribute.save/write", ordinaryEdit, 200).get("data");
		assertPanelResultValid("platform:Attribute.save", saved);
		assertEquals("Small", saved.at("/value/options/0/label").asText());
		var update = ArgumentCaptor.forClass(AttributeUpdate.class);
		verify(service).updateAttribute(eq("Device"), eq("size"), update.capture(), eq(user), eq("en"));
		assertEquals("Large", update.getValue().showName());
		assertEquals("Stored description", update.getValue().attrDesc());
		assertNull(update.getValue().options());
		assertNull(update.getValue().primaryKey());

		var replace = object("target", target, "input", object("values", object("primaryKey", true, "options", List.of()),
				"submittedFields", List.of("/primaryKey", "/options")));
		var impact = panel(access, "platform:Attribute.save/impact", object("calls", List.of(replace)), 200).get("data");
		assertEquals(2, impact.get("total").asInt());
		assertEquals("[\"Device\",\"size\"]", impact.at("/objects/0/target/primaryKey").asText());
		assertEquals("[\"Device\",\"id\"]", impact.at("/objects/1/target/primaryKey").asText());
		var changed = panel(access, "platform:Attribute.save/write", replace, 200).get("data");
		verify(service).updateAttribute("Device", "size", new AttributeUpdate("Size", "Stored description", true, false,
				true, List.of(), "", "", "", "", "", ""), user, "en");
		assertEquals("[\"Device\",\"id\"]", changed.at("/changed/2/primaryKey").asText());
		when(service.attributes("Device", DOMAIN, "en")).thenReturn(List.of(
				new AttributeView("Device", "size", "Size", "int", "", true, false, true)));
		assertTrue(panel(access, "platform:Attribute.save/impact", object("calls", List.of(replace)), 200).get("data").isNull());
	}

	@Test
	void panelObjectTypeDeleteShowsReferencedProductsAndPassesThroughConflict() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var target = object("kind", "object", "objectType", "platform:ObjectType", "primaryKey", "Device");
		var call = object("target", target, "input", Map.of());
		var detail = new Product("detail", "Device details", false);
		var references = new References(List.of(detail), List.of(new Product("projection", "Devices", true)),
				List.of(detail), 2, true, true);
		when(service.objectType("Device", DOMAIN, "en"))
				.thenReturn(new ObjectTypeView("Device", "Device", "", 2, 0, 0, Map.of(), List.of()));
		when(service.deletionImpact("Device", user, "en"))
				.thenReturn(new OntologyModelService.DeletionImpact(List.of(), references));
		when(products.detailLabel(detail, "en")).thenReturn("Object detail configuration · Device details (detail)");
		when(products.guidance(references, "en")).thenReturn("Two hidden references. Clear Object Detail Configuration.");
		when(service.deleteObjectType("Device", user, "en")).thenThrow(
				OntologyModelException.conflict("OBJECT_TYPE_IN_USE", "Clear Object Detail Configuration", references.details()));

		var impact = panel(access, "objectTypes.delete/impact", object("calls", List.of(call)), 200).get("data");
		assertEquals(5, impact.get("total").asInt());
		assertTrue(impact.get("summary").asText().contains("Two hidden references"));
		assertEquals("platform:ProductPanel", impact.at("/objects/1/target/objectType").asText());
		assertEquals("Object detail configuration · Device details (detail)", impact.at("/objects/1/label").asText());
		assertEquals("platform:ProductProjection", impact.at("/objects/2/target/objectType").asText());
		var refusal = panel(access, "objectTypes.delete/write", call, 409);
		assertEquals("refusal", refusal.get("kind").asText());
		assertEquals("OBJECT_TYPE_IN_USE", refusal.get("code").asText());
		assertEquals(2, refusal.at("/details/hiddenCount").asInt());
	}

	@Test
	void panelObjectTypeDeletePreservesReadAdmissionAndReportsCascadingRelationships() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var target = object("kind", "object", "objectType", "platform:ObjectType", "primaryKey", "Device");
		var call = object("target", target, "input", Map.of());
		var impactBody = object("calls", List.of(call));
		when(service.objectType("Device", DOMAIN, "en"))
				.thenReturn(new ObjectTypeView("Device", "Device display", "", 2, 0, 1, Map.of(), List.of()));
		when(service.deletionImpact("Device", user, "en")).thenReturn(new OntologyModelService.DeletionImpact(
				List.of(new RelationshipView("owns", "Device", "Site", "Owns", "site_id", "id", "", "")), References.EMPTY));
		when(service.deleteObjectType("Device", user, "en")).thenReturn(new ClassDeletion(List.of("owns")));
		var impact = panel(access, "objectTypes.delete/impact", impactBody, 200).get("data");
		assertEquals(2, impact.get("total").asInt());
		assertEquals("owns", impact.at("/objects/1/target/primaryKey").asText());
		var deleted = panel(access, "objectTypes.delete/write", call, 200).get("data");
		assertEquals("owns", deleted.at("/value/relationships/0").asText());
		assertEquals(deleted.at("/changed"), deleted.at("/removed"));
		assertEquals("platform:Relationship", deleted.at("/removed/1/objectType").asText());
		doThrow(new ResponseStatusException(HttpStatus.FORBIDDEN)).when(access).require(OntologyModelController.Operations.READ);
		assertEquals("FORBIDDEN", panel(access, "objectTypes.delete/impact", impactBody, 403).at("/error/code").asText());
		assertEquals("Device", panel(access, "objectTypes.delete/label", object("id", "Device"), 200).at("/data/label").asText());
	}

	@Test
	void panelObjectTypeMaterializeConfirmsAndReturnsTheAdapterReceipt() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var dataService = mock(OntologyDataService.class);
		ReflectionTestUtils.setField(controller, "dataService", dataService);
		var target = object("kind", "object", "objectType", "platform:ObjectType", "primaryKey", "Device");
		var call = object("target", target, "input", Map.of());
		when(service.objectType("Device", DOMAIN, "en"))
				.thenReturn(new ObjectTypeView("Device", "Device display", "", 2, 0, 0, Map.of(), List.of()));
		var result = new io.ontomato.dataengine.dataAdapter.SchemaMaterializationResult(
				"postgresql", List.of("device"), List.of(), List.of(), List.of(), List.of());
		when(dataService.materializeObjectType(DOMAIN, "Device", user)).thenReturn(result);

		var impact = panel(access, "objectTypes.materialize/impact",
				object("calls", List.of(call)), 200).get("data");
		assertTrue(impact.get("summary").asText().contains("Device display"));
		var written = panel(access, "objectTypes.materialize/write", call, 200).get("data");
		assertEquals("postgresql", written.at("/value/adapterType").asText());
		assertEquals("device", written.at("/value/createdTables/0").asText());
		assertEquals("platform:ObjectType", written.at("/changed/0/objectType").asText());
	}

	@Test
	void panelObjectTypeSaveUsesTheDraftIdentityAndTheSelectedIdentity() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var view = new ObjectTypeView("Device", "Device display", "Stored", 2, 0, 1,
				Map.of("status", "ok", "count", 1, "name", "id"), List.of("id"));
		when(service.objectType("Device", DOMAIN, "en")).thenReturn(view);
		when(service.createObjectType(any(), eq(user), eq("en"))).thenReturn(view);
		when(service.updateObjectType(eq("Device"), any(), eq(user), eq("en"))).thenReturn(view);
		var draft = object("target", object("kind", "draft"), "input", object(
				"values", object("className", "Device", "primaryKeyName", "id", "showName", "Device display")));
		var created = panel(access, "platform:ObjectType.save/write", draft, 200).get("data");
		assertPanelResultValid("platform:ObjectType.save", created);
		verify(service).createObjectType(new ObjectTypeCreate("Device", "id", "Device display", null), user, "en");
		assertEquals("Device", created.at("/created/primaryKey").asText());
		assertEquals("Device", created.at("/changed/0/primaryKey").asText());
		var edit = object("target", object("kind", "object", "objectType", "platform:ObjectType", "primaryKey", "Device"),
				"input", object("values", object("className", "Site", "showName", "New"), "submittedFields", List.of("/showName")));
		var updated = panel(access, "platform:ObjectType.save/write", edit, 200).get("data");
		assertPanelResultValid("platform:ObjectType.save", updated);
		assertTrue(updated.path("created").isMissingNode());
		verify(service).updateObjectType("Device", new ObjectTypeUpdate("New", "Stored", "", "", "", false, "", "", ""),
				user, "en");
	}

	@Test
	void panelObjectTypeSaveCarriesGovernanceFieldsToTheOwner() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var view = new ObjectTypeView("Instrument", "Instrument display", "仪器", 1, 0, 0,
				Map.of("status", "ok", "count", 1, "name", "instrument_no"), List.of("instrument_no"),
				"设备管理部", "设备,仪器", "core", true, "可巡检,有生命周期",
				"状态线：运行状态；历史来源：审计表", "业务方确认");
		when(service.createObjectType(any(), eq(user), eq("en"))).thenReturn(view);
		var draft = object("target", object("kind", "draft"), "input", object("values",
				object("className", "Instrument", "primaryKeyName", "instrument_no", "showName", "Instrument",
						"classDesc", "仪器", "owner", "设备管理部", "synonyms", "设备,仪器",
						"modelTier", "core", "coreLocked", true, "capabilityTags", "可巡检,有生命周期",
						"lifecycleNotes", "状态线：运行状态；历史来源：审计表", "designDecisions", "业务方确认")));
		assertPanelResultValid("platform:ObjectType.save", panel(access, "platform:ObjectType.save/write", draft, 200).get("data"));
		var captured = ArgumentCaptor.forClass(ObjectTypeCreate.class);
		verify(service).createObjectType(captured.capture(), eq(user), eq("en"));
		assertEquals("设备管理部", captured.getValue().owner());
		assertEquals("设备,仪器", captured.getValue().synonyms());
		assertEquals("core", captured.getValue().modelTier());
		assertEquals(true, captured.getValue().coreLocked());
		assertEquals("可巡检,有生命周期", captured.getValue().capabilityTags());
		assertEquals("状态线：运行状态；历史来源：审计表", captured.getValue().lifecycleNotes());
		assertEquals("业务方确认", captured.getValue().designDecisions());
	}

	@Test
	void panelAttributeDraftAndPrimaryKeyActionReportTheOldAndNewKeys() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var options = List.of(new AttributeOption(1, "Small", "info"));
		var oldKey = new AttributeView("Device", "id", "ID", "int", "", true, false, true);
		var next = new AttributeView("Device", "size", "Size", "int", "", true, false, true, options);
		when(service.objectType("Device", DOMAIN, "en"))
				.thenReturn(new ObjectTypeView("Device", "Device display", "", 1, 0, 1, Map.of(), List.of()));
		when(service.attributes("Device", DOMAIN, "en")).thenReturn(List.of(oldKey));
		when(service.createAttribute(eq("Device"), any(), eq(user), eq("en"))).thenReturn(next);
		var call = object("target", object("kind", "draft"), "input", object(
				"values", object("className", "Device", "name", "size", "showName", "Size", "type", "int",
						"primaryKey", true, "options", options)));
		var preview = panel(access, "platform:Attribute.save/impact", object("calls", List.of(call)), 200).get("data");
		assertEquals("[\"Device\",\"id\"]", preview.at("/objects/1/target/primaryKey").asText());
		var saved = panel(access, "platform:Attribute.save/write", call, 200).get("data");
		assertPanelResultValid("platform:Attribute.save", saved);
		assertEquals("[\"Device\",\"size\"]", saved.at("/created/primaryKey").asText());
		assertEquals("[\"Device\",\"id\"]", saved.at("/changed/2/primaryKey").asText());
		verify(service).createAttribute("Device", new AttributeCreate("size", "Size", "int", null, null, null, true, options),
				user, "en");

		when(service.setPrimaryKey("Device", "size", user, "en")).thenReturn(List.of(next,
				new AttributeView("Device", "id", "ID", "int", "", true, false, false)));
		var selected = object("target", object("kind", "object", "objectType", "platform:Attribute",
				"primaryKey", "[\"Device\",\"size\"]"), "input", object());
		var result = panel(access, "attributes.setPrimaryKey/write", selected, 200).get("data");
		assertPanelResultValid("attributes.setPrimaryKey", result);
		assertTrue(result.at("/value/attributes/0/primaryKey").asBoolean());
		assertFalse(result.at("/value/attributes/1/primaryKey").asBoolean());
		assertEquals("Device", result.at("/changed/2/primaryKey").asText());
	}

	@Test
	void panelRelationshipUsesStoredEndpointsAndAttributeDeletePreservesTheOwnerRefusal() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var relation = new RelationshipView("owns", "Device", "Site", "Owns", "site_id", "id", "", "");
		when(service.relationship("owns", DOMAIN, "en")).thenReturn(relation);
		when(service.createRelationship(any(), eq(user), eq("en"))).thenReturn(relation);
		when(service.updateRelationship(eq("owns"), any(), eq(user), eq("en"))).thenReturn(relation);
		var draft = object("target", object("kind", "draft"), "input", object("values",
				object("relationship", "owns", "fromclass", "Device", "toclass", "Site",
						"desc", "Owns", "fromField", "site_id", "toField", "id")));
		var created = panel(access, "platform:Relationship.save/write", draft, 200).get("data");
		assertPanelResultValid("platform:Relationship.save", created);
		verify(service).createRelationship(new RelationshipCreate("owns", "Device", "Site", "Owns", "site_id", "id"), user, "en");
		assertEquals("Site", created.at("/changed/2/primaryKey").asText());

		var target = object("kind", "object", "objectType", "platform:Relationship", "primaryKey", "owns");
		var edit = object("target", target, "input", object("values", object("relationship", "runs", "desc", "Updated"),
				"submittedFields", List.of("/desc")));
		assertPanelResultValid("platform:Relationship.save", panel(access, "platform:Relationship.save/write", edit, 200).get("data"));
		verify(service).updateRelationship("owns", new RelationshipUpdate("Updated", "site_id", "id", "", "", ""),
				user, "en");
		var deleted = panel(access, "relationships.delete/write", object("target", target, "input", object()), 200);
		assertEquals("owns", deleted.at("/data/removed/0/primaryKey").asText());
		assertEquals("Site", deleted.at("/data/changed/2/primaryKey").asText());

		var attribute = object("target", object("kind", "object", "objectType", "platform:Attribute",
				"primaryKey", "[\"Device\",\"site_id\"]"), "input", object());
		doThrow(OntologyModelException.conflict("ATTRIBUTE_IN_USE", "Attribute is used by relationships: owns",
				Map.of("relationships", List.of("owns")))).when(service).deleteAttribute("Device", "site_id", user, "en");
		var refusal = panel(access, "attributes.delete/write", attribute, 409);
		assertEquals("refusal", refusal.get("kind").asText());
		assertEquals("ATTRIBUTE_IN_USE", refusal.get("code").asText());
		assertEquals("owns", refusal.at("/details/relationships/0").asText());
	}

	@Test
	void panelWriteProjectsFieldErrorsAndPreservesKnownOwnerFailures() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var call = object("target", object("kind", "draft"), "input", object("values", object("className", "Device")));
		when(service.createObjectType(any(), eq(user), eq("en")))
				.thenThrow(OntologyModelException.validation(
						List.of(FormFields.error("/values/showName", "required", "A display name is required")),
						"Some fields are invalid"))
				.thenThrow(new OntologyModelException(503, "MODEL_UNAVAILABLE", "Model unavailable", Map.of()));
		var refusal = panel(access, "platform:ObjectType.save/write", call, 422);
		assertEquals("refusal", refusal.get("kind").asText());
		assertEquals("/showName", refusal.at("/errors/0/field").asText());
		var failure = panel(access, "platform:ObjectType.save/write", call, 503);
		assertEquals("failure", failure.get("kind").asText());
		assertEquals("MODEL_UNAVAILABLE", failure.at("/details/code").asText());
	}

	@Test
	void panelMissingAttributeEditKeepsTheFieldNameAndUsesTheRequestLanguage() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var selected = object("kind", "object", "objectType", "platform:Attribute",
				"primaryKey", "[\"Device\",\"site_id\"]");
		var call = object("target", selected, "input", object("values", object("showName", "Site"),
				"submittedFields", List.of("/showName")));
		var messages = Map.of("en", "Attribute site_id not found", "zh-CN", "属性 site_id 不存在");
		for (var entry : messages.entrySet()) {
			when(service.attributes("Device", DOMAIN, entry.getKey())).thenReturn(List.of());
			var refusal = panel(access, "platform:Attribute.save/write", call, entry.getKey(), 404);
			assertEquals("refusal", refusal.at("/kind").asText());
			assertEquals("ATTRIBUTE_NOT_FOUND", refusal.at("/code").asText());
			assertEquals(entry.getValue(), refusal.at("/message").asText());
		}
	}

	@Test
	void panelMissingPrimaryKeyImpactUsesTheRequestLanguage() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var target = object("kind", "object", "objectType", "platform:Attribute",
				"primaryKey", "[\"Device\",\"site_id\"]");
		var body = object("calls", List.of(object("target", target, "input", object())));
		var messages = Map.of("en", "Attribute not found", "zh-TW", "屬性不存在");
		for (var entry : messages.entrySet()) {
			String lang = entry.getKey();
			when(service.objectType("Device", DOMAIN, lang)).thenReturn(
					new ObjectTypeView("Device", "Device", "", 0, 0, 0, Map.of(), List.of()));
			when(service.attributes("Device", DOMAIN, lang)).thenReturn(List.of());
			var error = panel(access, "attributes.setPrimaryKey/impact", body, lang, 404);
			assertEquals("ATTRIBUTE_NOT_FOUND", error.at("/error/code").asText());
			assertEquals(entry.getValue(), error.at("/error/message").asText());
		}
	}

	@Test
	void panelLocalizesGenericInvalidRequestsAndKeepsExplicitOwnerReasons() throws Exception {
		var access = mock(ManagementRequestAccess.class);
		var unknown = panel(access, "unknown/label", object("id", "Device"), "fr", 404);
		assertEquals("NOT_FOUND", unknown.at("/error/code").asText());
		assertEquals("Requête invalide", unknown.at("/error/message").asText());

		var invalid = panel(access, "platform:ObjectType.save/write", object("target", object("kind", "draft")), "fr", 400);
		assertEquals("INVALID_REQUEST", invalid.at("/code").asText());
		assertEquals("Requête invalide", invalid.at("/message").asText());
		assertEquals("Requête invalide", invalid.at("/details/message").asText());

		when(service.createObjectType(any(), eq(user), eq("fr"))).thenThrow(
				new OntologyModelException(400, "INVALID_REQUEST", "Nom réservé", Map.of("className", "Device")));
		var call = object("target", object("kind", "draft"), "input", object("values", object("className", "Device")));
		var refused = panel(access, "platform:ObjectType.save/write", call, "fr", 400);
		assertEquals("INVALID_REQUEST", refused.at("/code").asText());
		assertEquals("Nom réservé", refused.at("/message").asText());
		assertEquals("Device", refused.at("/details/className").asText());
	}

	@Test
	void panelErrorBundlesCarryAllMessagesAndKeepTheFieldPlaceholder() throws Exception {
		String prefix = "ontologyModel.panelErrors.";
		var placeholder = Pattern.compile("\\{(\\w+)\\}");
		for (var locale : List.of("", "_zh_CN", "_zh_TW", "_ar", "_fr", "_de", "_it", "_ja")) {
			var copy = new Properties();
			try (var reader = new InputStreamReader(getClass().getResourceAsStream(
					"/ontology_model_panel" + locale + ".properties"), StandardCharsets.UTF_8)) {
				copy.load(reader);
			}
			for (var key : List.of("attributeNotFound", "namedAttributeNotFound", "invalidRequest")) {
				String message = copy.getProperty(prefix + key, "");
				assertFalse(message.isBlank(), locale + " " + key);
				var names = placeholder.matcher(message).results().map(match -> match.group(1)).toList();
				assertEquals("namedAttributeNotFound".equals(key) ? List.of("name") : List.of(), names, locale + " " + key);
			}
		}
	}

	private static void assertPanelResultValid(String operation, JsonNode receipt) {
		var declaration = OntologyModelPanelDeclarations.declarations().stream()
				.map(item -> item.operation()).filter(item -> operation.equals(item.get("id"))).findFirst().orElseThrow();
		var mapper = new MappingJackson2HttpMessageConverter().getObjectMapper();
		var schema = JsonSchemaFactory.getInstance(SpecVersion.VersionFlag.V7)
				.getSchema(mapper.<JsonNode>valueToTree(declaration.get("resultSchema")));
		var errors = schema.validate(receipt.path("value"));
		assertTrue(errors.isEmpty(), () -> operation + " returned a value rejected by its result schema: " + errors);
	}

	private JsonNode panel(ManagementRequestAccess access, String operation, ObjectNode body, int expectedStatus)
			throws Exception {
		return panel(access, operation, body, "en", expectedStatus);
	}

	private JsonNode panel(ManagementRequestAccess access, String operation, ObjectNode body, String lang, int expectedStatus)
			throws Exception {
		var converter = new MappingJackson2HttpMessageConverter();
		var mapper = converter.getObjectMapper();
		var boundary = MockMvcBuilders.standaloneSetup(new OntologyModelPanelOperations(controller, access, mapper, products))
				.setMessageConverters(converter).build();
		var response = boundary.perform(post(OntologyModelPanelDeclarations.PATH + "/" + operation)
				.header("Accept-Language", lang)
				.contentType(MediaType.APPLICATION_JSON).content(body.toString()))
				.andExpect(status().is(expectedStatus)).andReturn().getResponse();
		return mapper.readTree(response.getContentAsByteArray());
	}

	private MockMvc mvc() {
		return MockMvcBuilders.standaloneSetup(controller)
				.setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
	}
}
