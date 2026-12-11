package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Product;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.References;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import static io.ontomato.dataengine.service.authorization.CapabilityDefinitions.access;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.FormFields;
import io.ontomato.dataengine.service.FunctionCodeExplanationService;
import io.ontomato.dataengine.service.FunctionService;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.MetricViewService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Audience;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOptions;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.ObjectPolicyCandidate;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Selection;
import io.ontomato.dataengine.util.SpringBeanUtil;
import java.nio.charset.StandardCharsets;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

/** The function list's display names come from the owner in the request language. */
class FunctionPanelEndpointTest {
  private final CoreAssetProductReferences products = mock(CoreAssetProductReferences.class);
  private final FunctionService functionService = mock(FunctionService.class);
  private final LangService langService = mock(LangService.class);
  private final AuthorizationPolicies authorizationPolicies = mock(AuthorizationPolicies.class);
  private final FunctionController controller = new FunctionController();

  @BeforeEach
  void setup() {
    User user = mock(User.class);
    when(user.getId()).thenReturn("user-1");
    when(user.getDomainId()).thenReturn("domain");
    SaTokenIdentityService identityService = mock(SaTokenIdentityService.class);
    when(identityService.getCurrentUser()).thenReturn(user);
    GenericApplicationContext context = new GenericApplicationContext();
    context.registerBean(SaTokenIdentityService.class, () -> identityService);
    context.refresh();
    new SpringBeanUtil().setApplicationContext(context);
    ReflectionTestUtils.setField(controller, "definitions", io.ontomato.dataengine.service.authorization.CapabilityDefinitionTestSupport.allowedDefinitions("domain", "user-1"));
    ReflectionTestUtils.setField(controller, "functionService", functionService);
    ReflectionTestUtils.setField(controller, "authorizationPolicies", authorizationPolicies);
    ReflectionTestUtils.setField(controller, "productReferences", products);
    ReflectionTestUtils.setField(controller, "langService", langService);
    ReflectionTestUtils.setField(controller, "objectMapper", new ObjectMapper());
    when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));
  }

  @Test
  void deletionImpactListsVisibleProductReferences() throws Exception {
    var selected = function("f1", "Selected", Function.OPERATION_READ);
    when(functionService.queryById("f1")).thenReturn(selected);
    var references = new References(List.of(new Product("p1", "Orders", false)),
        List.of(new Product("v1", "Publish", true)), List.of(), 1, true, false);
    when(products.find(any(), eq(Asset.FUNCTION), eq(List.of("f1")))).thenReturn(References.EMPTY, references);
    when(products.guidance(references, "en")).thenReturn("One hidden reference. Clear the affected products.");
    String call = """
        {"calls":[{"target":{"kind":"object","objectType":"platform:Function","primaryKey":"f1"},"input":{}}]}
        """;
    assertEquals(1, perform(FunctionPanelOperations.DELETE_IMPACT_PATH, call).getJSONObject("data").getIntValue("total"));
    var impact = perform(FunctionPanelOperations.DELETE_IMPACT_PATH, call).getJSONObject("data");
    assertEquals(4, impact.getIntValue("total"));
    assertTrue(impact.getString("summary").contains("Deletion will be refused"));
    assertTrue(impact.getString("summary").contains("One hidden reference"));
    var panel = impact.getJSONArray("objects").getJSONObject(1);
    assertEquals("platform:ProductPanel", panel.getJSONObject("target").getString("objectType"));
    assertEquals("Orders (p1)", panel.getString("label"));
    var projection = impact.getJSONArray("objects").getJSONObject(2);
    assertEquals("platform:ProductProjection", projection.getJSONObject("target").getString("objectType"));
    assertEquals("Publish (v1)", projection.getString("label"));
    selected.setDomainId("other-domain");
    assertEquals("FUNCTION_NOT_FOUND", perform(FunctionPanelOperations.DELETE_IMPACT_PATH, call).getString("code"));
    perform(FunctionPanelOperations.DELETE_IMPACT_PATH, "{\"calls\":[]}", 400);
  }

  @Test
  void theListCarriesTheOperationLabelAndKeepsTheFunctionFields() throws Exception {
    when(functionService.listVisible(isNull(), isNull(), any(SubjectContext.class))).thenReturn(List.of(
        function("f1", "Revenue query", Function.OPERATION_READ),
        function("f2", "Write order", Function.OPERATION_WRITE),
        function("f3", "Product source", Function.OPERATION_PRODUCT)));

    JSONObject body = perform("/function/queryList", "{}");

    JSONArray data = body.getJSONArray("data");
    assertEquals("Revenue query", data.getJSONObject(0).getString("name"));
    assertEquals(Function.OPERATION_READ, data.getJSONObject(0).getString("operation"));
    assertEquals("PanelForm.operation.read", data.getJSONObject(0).getString("operationLabel"));
    assertEquals("PanelForm.operation.write", data.getJSONObject(1).getString("operationLabel"));
    assertEquals("PanelForm.operation.product", data.getJSONObject(2).getString("operationLabel"));
  }

  @Test
  void aSingleReadRefusesAFunctionOutsideThisDomainOrMissing() throws Exception {
    Function elsewhere = function("f9", "Other domain query", Function.OPERATION_READ);
    elsewhere.setDomainId("other");
    when(functionService.queryById("f9")).thenReturn(elsewhere);
    when(functionService.queryById("missing")).thenReturn(null);

    for (String id : List.of("f9", "missing")) {
      JSONObject body = perform("/function/queryById", "{\"id\":\"" + id + "\"}");

      assertFalse(body.getBooleanValue("success"));
      assertEquals("FUNCTION_NOT_FOUND", body.getString("code"));
      assertEquals("Function.notFound", body.getString("message"));
      assertFalse(body.containsKey("data"));
    }
  }

  @Test
  void aSingleReadCarriesTheOperationLabel() throws Exception {
    when(functionService.queryById("f1")).thenReturn(function("f1", "Revenue query", Function.OPERATION_READ));

    JSONObject body = perform("/function/queryById", """
        {"id":"f1"}""");

    JSONObject data = body.getJSONObject("data");
    assertEquals(Function.OPERATION_READ, data.getString("operation"));
    assertEquals("PanelForm.operation.read", data.getString("operationLabel"));
  }

  @Test
  void aSaveReturnsTheOperationLabel() throws Exception {
    when(functionService.save(any(), eq("en"))).thenReturn(function("f1", "Revenue query", Function.OPERATION_READ));

    JSONObject body = perform("/function/save", """
        {"name":"Revenue query","operation":"OPERATION_READ"}""");

    JSONObject data = body.getJSONObject("data");
    assertEquals(Function.OPERATION_READ, data.getString("operation"));
    assertEquals("PanelForm.operation.read", data.getString("operationLabel"));
  }

  @Test
  void aSaveThatNamesItsSubmittedFieldsKeepsEveryOtherSavedValue() throws Exception {
    Function stored = function("f1", "Revenue query", Function.OPERATION_READ);
    stored.setLogic("Sum the amounts");
    stored.setDescription("Reads revenue");
    when(functionService.queryById("f1")).thenReturn(stored);
    when(functionService.save(any(), eq("en"))).thenReturn(stored);

    JSONObject body = perform("/function/save", """
        {"id":"f1","logic":"Count the orders","submittedFields":["/logic"]}""");

    assertTrue(body.getBooleanValue("success"), body.toJSONString());
    org.mockito.ArgumentCaptor<Function> saved = org.mockito.ArgumentCaptor.forClass(Function.class);
    verify(functionService).save(saved.capture(), eq("en"));
    assertEquals("f1", saved.getValue().getId());
    assertEquals("Revenue query", saved.getValue().getName());
    assertEquals("Reads revenue", saved.getValue().getDescription());
    assertEquals(Function.OPERATION_READ, saved.getValue().getOperation());
    assertEquals("Count the orders", saved.getValue().getLogic());

    Function elsewhere = function("f9", "Other", Function.OPERATION_READ);
    elsewhere.setDomainId("other");
    when(functionService.queryById("f9")).thenReturn(elsewhere);
    JSONObject refused = perform("/function/save", """
        {"id":"f9","logic":"x","submittedFields":["/logic"]}""");
    assertEquals("FUNCTION_NOT_FOUND", refused.getString("code"));
  }

  @Test
  void aRefusalIsAnEnvelopeCodeWhileAFailureKeepsAMessageOnly() throws Exception {
    when(functionService.save(any(), eq("en")))
        .thenThrow(new OwnerRefusal("FUNCTION_SYSTEM", "Function.cannotModifySystem"));
    JSONObject refused = perform("/function/save", """
        {"name":"Revenue query","operation":"OPERATION_READ"}""");
    assertFalse(refused.getBooleanValue("success"));
    assertEquals("FUNCTION_SYSTEM", refused.getString("code"));
    assertEquals("Function.cannotModifySystem", refused.getString("message"));

    when(functionService.save(any(), eq("en"))).thenThrow(new IllegalStateException("execution failed"));
    JSONObject failed = perform("/function/save", """
        {"name":"Revenue query","operation":"OPERATION_READ"}""");
    assertFalse(failed.getBooleanValue("success"));
    assertFalse(failed.containsKey("code"));
    assertEquals("execution failed", failed.getString("message"));
  }

  @Test
  void deleteAndFormReportOwnerRefusalsWithTheirCodes() throws Exception {
    doThrow(new OwnerRefusal("FUNCTION_REFERENCED", "Function.referencedByMetricView"))
        .when(functionService).delete("f1", "domain", "en");
    JSONObject deleted = perform("/function/delete", """
        {"id":"f1"}""");
    assertFalse(deleted.getBooleanValue("success"));
    assertEquals("FUNCTION_REFERENCED", deleted.getString("code"));
    assertEquals("Function.referencedByMetricView", deleted.getString("message"));

    when(functionService.form(any(), eq("en"), any(SubjectContext.class)))
        .thenThrow(new OwnerRefusal("FUNCTION_NOT_FOUND", "Function not found"));
    JSONObject form = perform("/function/form", """
        {"target":{"kind":"object","objectType":"platform:Function","primaryKey":"missing"},"changedField":null}""");
    assertFalse(form.getBooleanValue("success"));
    assertEquals("FUNCTION_NOT_FOUND", form.getString("code"));
    assertEquals("Function not found", form.getString("message"));
    assertFalse(form.containsKey("fields"));
  }

  @Test
  void aDraftsFieldErrorsAreASuccessfulFormRead() throws Exception {
    when(functionService.form(any(), eq("en"), any(SubjectContext.class))).thenReturn(JSONObject.of(
        "fields", new JSONArray(), "values", JSONObject.of("name", ""),
        "errors", List.of(FormFields.error("/files", "required", "files are required")),
        "save", JSONObject.of("path", "/function/save")));

    JSONObject body = perform("/function/form", """
        {"target":{"kind":"draft"},"values":{"name":""},"changedField":null}""");

    assertTrue(body.getBooleanValue("success"));
    JSONArray errors = body.getJSONObject("data").getJSONArray("errors");
    assertEquals(1, errors.size());
    assertEquals("/files", errors.getJSONObject(0).getString("field"));
    assertEquals("required", errors.getJSONObject(0).getString("code"));
    assertEquals("files are required", errors.getJSONObject(0).getString("message"));
  }

  @Test
  void aSaveRefusedAtAFieldCarriesTheFieldError() throws Exception {
    when(functionService.save(any(), eq("en"))).thenThrow(new OwnerFieldRefusal(
        "FUNCTION_FILES_INVALID", "/files", "invalid_object", "Function.files must include main.py"));

    JSONObject body = perform("/function/save", """
        {"name":"Revenue query","operation":"OPERATION_READ"}""");

    assertFalse(body.getBooleanValue("success"));
    assertEquals("FUNCTION_FILES_INVALID", body.getString("code"));
    assertEquals("Function.files must include main.py", body.getString("message"));
    JSONArray errors = body.getJSONArray("errors");
    assertEquals(1, errors.size());
    assertEquals("/files", errors.getJSONObject(0).getString("field"));
    assertEquals("invalid_object", errors.getJSONObject(0).getString("code"));
    assertEquals("Function.files must include main.py", errors.getJSONObject(0).getString("message"));
  }

  @Test
  void panelSaveKeepsTheSubmittedFieldsAndUsesTheExplicitPublicationAndExplanation() throws Exception {
    var stored = function("f1", "Revenue query", Function.OPERATION_READ);
    stored.setDescription("Saved description");
    when(functionService.queryById("f1")).thenReturn(stored);
    var selection = new Selection(Audience.policy, "readers");
    when(authorizationPolicies.firstPublicationOptions(any(), any())).thenReturn(new FirstPublicationOptions(
        Audience.self, "", "", "", "", true, List.of(), List.of(new ObjectPolicyCandidate("readers", "Readers"))));
    when(functionService.save(any(), eq("run-123"), eq("en"), eq(selection))).thenReturn(stored);

    var response = perform("/internal/panel/function/save", """
        {"target":{"kind":"object","objectType":"platform:Function","primaryKey":"f1"},
         "input":{"values":{"description":"Do not submit this","logic":"Count orders","explanationRef":null},
         "submittedFields":["/logic"],"publicationAccess":{"kind":"policy","policyId":" readers "},
         "explanationRef":"run-123"}}""");

    assertEquals("success", response.getString("kind"), response::toJSONString);
    assertEquals("f1", response.getJSONObject("data").getString("id"));
    var saved = org.mockito.ArgumentCaptor.forClass(Function.class);
    verify(functionService).save(saved.capture(), eq("run-123"), eq("en"), eq(selection));
    assertEquals("Saved description", saved.getValue().getDescription());
    assertEquals("Count orders", saved.getValue().getLogic());
  }

  @Test
  void panelSaveKeepsFormPublicationAndOmitsAClearedExplanationReference() throws Exception {
    var selection = new Selection(Audience.domain, null);
    when(authorizationPolicies.firstPublicationOptions(any(), any())).thenReturn(new FirstPublicationOptions(
        Audience.self, "", "", "", "", false, List.of(), List.of()));
    when(functionService.save(any(), eq("en"), eq(selection)))
        .thenReturn(function("f1", "Revenue query", Function.OPERATION_READ));

    for (String cleared : List.of("null", "\"\"")) {
      var response = perform("/internal/panel/function/save", """
          {"target":{"kind":"draft"},"input":{"values":{"name":"Revenue query","operation":"OPERATION_READ",
           "publicationAccess":{"kind":"domain"},"explanationRef":%s}}}
          """.formatted(cleared));
      assertEquals("success", response.getString("kind"), response::toJSONString);
      assertEquals("f1", response.getJSONObject("data").getString("id"));
    }
  }

  @Test
  void panelSaveWithoutPublicationAccessUsesTheDraftPathUnlessExplicitlyPublishing() throws Exception {
    var stored = function("f1", "Revenue query", Function.OPERATION_READ);
    when(functionService.save(any(), eq("en"))).thenReturn(stored);
    when(functionService.save(any(), eq("en"), eq(Selection.SELF))).thenReturn(stored);
    when(authorizationPolicies.firstPublicationOptions(any(), any())).thenReturn(new FirstPublicationOptions(
        Audience.self, "", "", "", "", false, List.of(), List.of()));

    var draft = perform("/internal/panel/function/save", """
        {"target":{"kind":"draft"},"input":{"values":{"name":"Revenue query","operation":"OPERATION_READ"}}}""");
    assertEquals("success", draft.getString("kind"), draft::toJSONString);
    verifyNoInteractions(authorizationPolicies);

    var published = perform("/internal/panel/function/save", """
        {"target":{"kind":"draft"},"input":{"values":{"name":"Revenue query","operation":"OPERATION_READ"},"publish":true}}""");
    assertEquals("success", published.getString("kind"), published::toJSONString);
    verify(functionService).save(any(), eq("en"), eq(Selection.SELF));
  }

  @Test
  void panelSaveRejectsAnIdInADraftOrAnIdDifferentFromTheSelectedFunction() throws Exception {
    var draft = perform("/internal/panel/function/save", """
        {"target":{"kind":"draft"},"input":{"values":{"id":"other"}}}""", 400, "zh-CN");
    assertEquals("refusal", draft.getString("kind"));
    assertEquals("TARGET_ID_MISMATCH", draft.getString("code"));
    assertEquals("新建对象不能携带 ID", draft.getString("message"));
    var existing = perform("/internal/panel/function/save", """
        {"target":{"kind":"object","objectType":"platform:Function","primaryKey":"f1"},
         "input":{"values":{"id":"other"}}}""", 400, "zh-CN");
    assertEquals("refusal", existing.getString("kind"));
    assertEquals("TARGET_ID_MISMATCH", existing.getString("code"));
    assertEquals("提交值指定了另一个对象", existing.getString("message"));
    verifyNoInteractions(functionService);
  }

  @Test
  void panelDraftUsesTheEmbeddedDefinitionAndReturnsTheFullExplanation() throws Exception {
    var explainer = mock(FunctionCodeExplanationService.class);
    ReflectionTestUtils.setField(controller, "explanationService", explainer);
    when(explainer.explainDraft(eq(Function.OPERATION_READ), anyList(), anyList(), any(),
        eq(new Owner("user-1", "domain")), eq("en")))
        .thenReturn(new FunctionCodeExplanationService.ExplainedFunction(
            "run-123", JSONArray.of(JSONObject.of("id", "s1")), null, JSONObject.of("source", "example"),
            "hash", Function.EXPLANATION_VERSION));

    var response = perform("/internal/panel/function/explain-draft", """
        {"input":{"draft":{"function":{"operation":"  ","files":[{"path":"main.py","content":"# ontomato-python:2"}],
         "parameters":[{"name":"year","type":"TYPE_NUMBER","value":2026}],
         "returnDef":{"columnLabels":{"total":"Total"}}}},"parameters":{"year":2000}}}""");

    assertEquals("success", response.getString("kind"));
    var result = response.getJSONObject("data");
    assertEquals("json", result.getString("kind"));
    assertEquals("run-123", result.getJSONObject("value").getString("explanationRef"));
    assertEquals("example", result.getJSONObject("value").getJSONObject("sourceAnalysis").getString("source"));
    verify(explainer).explainDraft(eq(Function.OPERATION_READ),
        argThat(files -> files.size() == 1 && "main.py".equals(files.getFirst().getPath())),
        argThat(parameters -> parameters.size() == 1 && Integer.valueOf(2026).equals(parameters.getFirst().getValue())),
        eq(JSONObject.of("total", "Total")), eq(new Owner("user-1", "domain")), eq("en"));
  }

  @Test
  void panelDraftDistinguishesInvalidFilesFromTheOriginalOwnerRefusal() throws Exception {
    var explainer = mock(FunctionCodeExplanationService.class);
    ReflectionTestUtils.setField(controller, "explanationService", explainer);
    var invalidFiles = perform("/internal/panel/function/explain-draft", """
        {"target":{"kind":"draft"},"input":{"draft":{"files":[]},"parameters":{}}}""", 400, "zh-CN");
    assertEquals("refusal", invalidFiles.getString("kind"));
    assertEquals("FUNCTION_FILES_REQUIRED", invalidFiles.getString("code"));
    assertEquals("解释草稿需要提供函数文件", invalidFiles.getString("message"));

    var invalidOperation = perform("/internal/panel/function/explain-draft", """
        {"target":{"kind":"draft"},"input":{"draft":{"operation":"OPERATION_PRODUCT",
         "files":[{"path":"main.py","content":"# ontomato-python:2"}]},"parameters":{}}}""", 422, "zh-CN");
    assertEquals("refusal", invalidOperation.getString("kind"));
    assertEquals("FUNCTION_OPERATION_INVALID", invalidOperation.getString("code"));
    assertEquals("operation: expected OPERATION_READ or OPERATION_WRITE", invalidOperation.getString("message"));
    verifyNoInteractions(explainer);
  }

  @Test
  void panelDraftKeepsTheUncodedOwnerFailureAndMissingTargetDistinct() throws Exception {
    var explainer = mock(FunctionCodeExplanationService.class);
    ReflectionTestUtils.setField(controller, "explanationService", explainer);
    when(explainer.explainDraft(anyString(), anyList(), anyList(), isNull(), any(), eq("zh-CN")))
        .thenThrow(new IllegalStateException("Explanation unavailable"));
    when(explainer.explainDraft(anyString(), anyList(), anyList(), isNull(), any(), eq("zh-Hant")))
        .thenThrow(new IllegalStateException());
    var draft = """
        "input":{"draft":{"files":[{"path":"main.py","content":"# ontomato-python:2"}]},"parameters":{}}
        """;
    var failure = perform("/internal/panel/function/explain-draft", "{" + draft + "}", 422, "zh-CN");
    assertEquals("failure", failure.getString("kind"));
    assertEquals("FUNCTION_EXPLAIN_DRAFT_REFUSED", failure.getString("code"));
    assertEquals("Explanation unavailable", failure.getString("message"));
    var noMessage = perform("/internal/panel/function/explain-draft", "{" + draft + "}", 422, "zh-Hant");
    assertEquals("failure", noMessage.getString("kind"));
    assertEquals("FUNCTION_EXPLAIN_DRAFT_REFUSED", noMessage.getString("code"));
    assertEquals("屬主拒絕了試執行", noMessage.getString("message"));

    var missing = perform("/internal/panel/function/explain-draft", """
        {"target":{"kind":"object","objectType":"platform:Function","primaryKey":"missing"},
        """ + draft + "}", 404);
    assertEquals("refusal", missing.getString("kind"));
    assertEquals("OWNER_UNAVAILABLE", missing.getString("code"));
  }

  @Test
  void panelDraftChecksEditAccessToTheSelectedMetricBeforeCallingTheExplainer() throws Exception {
    var explainer = mock(FunctionCodeExplanationService.class);
    var definitions = mock(CapabilityDefinitions.class);
    var metrics = mock(MetricViewService.class);
    var subject = mock(SubjectContext.class);
    var metric = new MetricView();
    metric.setId("m1");
    when(metrics.queryById("m1", "domain")).thenReturn(metric);
    when(definitions.current()).thenReturn(subject);
    doThrow(new ResponseStatusException(HttpStatus.FORBIDDEN, "Edit denied"))
        .when(definitions).require(subject, access(metric, Verb.EDIT));
    ReflectionTestUtils.setField(controller, "explanationService", explainer);
    ReflectionTestUtils.setField(controller, "definitions", definitions);
    ReflectionTestUtils.setField(controller, "metricViewService", metrics);

    perform("/internal/panel/function/explain-draft", """
        {"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m1"},
         "input":{"draft":{"id":"other","function":{"files":[{"path":"main.py","content":"# ontomato-python:2"}]}},
         "parameters":{}}}""", 403);

    verify(definitions).require(subject, access(metric, Verb.EDIT));
    verifyNoInteractions(explainer);
  }

  private Function function(String id, String name, String operation) {
    Function function = new Function();
    function.setId(id);
    function.setName(name);
    function.setOrigin(Function.ORIGIN_USER);
    function.setOperation(operation);
    function.setDomainId("domain");
    return function;
  }

  private JSONObject perform(String path, String body) throws Exception {
    return perform(path, body, 200);
  }

  private JSONObject perform(String path, String body, int expectedStatus) throws Exception {
    return perform(path, body, expectedStatus, "en");
  }

  private JSONObject perform(String path, String body, int expectedStatus, String language) throws Exception {
    var mvc = MockMvcBuilders.standaloneSetup(controller)
        .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
    var response = mvc.perform(post(path)
            .header("Accept-Language", language)
            .contentType(MediaType.APPLICATION_JSON)
            .content(body))
        .andExpect(status().is(expectedStatus)).andReturn().getResponse();
    return JSON.parseObject(response.getContentAsString(StandardCharsets.UTF_8));
  }
}
