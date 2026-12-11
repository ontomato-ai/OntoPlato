package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Product;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.References;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Audience;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.ObjectPolicyCandidate;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Selection;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.metricView.MetricViewBinding;
import io.ontomato.dataengine.bean.metricView.MetricViewContent;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.FormFields;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.MetricViewForm;
import io.ontomato.dataengine.service.MetricViewService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.SpringBeanUtil;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.http.HttpStatus;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

/** The panel endpoints reach the owner with Jackson-bound bodies and return the panel's envelope. */
class MetricViewPanelEndpointTest {
  private final CoreAssetProductReferences products = mock(CoreAssetProductReferences.class);
  private final MetricViewService metricViewService = mock(MetricViewService.class);
  private final AuthorizationPolicies authorizationPolicies = mock(AuthorizationPolicies.class);
  private final MemberSubjectDirectory subjectDirectory = mock(MemberSubjectDirectory.class);
  private final LangService langService = mock(LangService.class);
  private final AgentExecutionScope executionScope = mock(AgentExecutionScope.class);
  private final MetricViewController controller = new MetricViewController(executionScope);
  private final User user = mock(User.class);
  private final UserDataPermission permission = new UserDataPermission();

  @BeforeEach
  void setup() {
    when(user.getId()).thenReturn("reviewer");
    when(user.getDomainId()).thenReturn("domain");
    SaTokenIdentityService identityService = mock(SaTokenIdentityService.class);
    when(identityService.getCurrentUser()).thenReturn(user);
    when(identityService.getCurrentUserDataPermission()).thenReturn(permission);
    GenericApplicationContext context = new GenericApplicationContext();
    context.registerBean(SaTokenIdentityService.class, () -> identityService);
    context.refresh();
    new SpringBeanUtil().setApplicationContext(context);
    ReflectionTestUtils.setField(controller, "definitions", io.ontomato.dataengine.service.authorization.CapabilityDefinitionTestSupport.allowedDefinitions("domain", "user-1"));
    ReflectionTestUtils.setField(controller, "identityService", identityService);
    ReflectionTestUtils.setField(controller, "metricViewService", metricViewService);
    ReflectionTestUtils.setField(controller, "authorizationPolicies", authorizationPolicies);
    ReflectionTestUtils.setField(controller, "subjectDirectory", subjectDirectory);
    ReflectionTestUtils.setField(controller, "productReferences", products);
    when(products.find(any(), eq(Asset.METRIC_VIEW), anyList())).thenReturn(References.EMPTY);
    ReflectionTestUtils.setField(controller, "langService", langService);
    ReflectionTestUtils.setField(controller, "objectMapper", new ObjectMapper());
    when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));
  }

  @Test
  void deletionImpactListsVisibleProductReferences() throws Exception {
    var selected = displayMetric();
    selected.setBindings(List.of());
    when(metricViewService.queryById("m1", "domain")).thenReturn(selected);
    var references = new References(List.of(new Product("p1", "Orders", false)),
        List.of(new Product("v1", "Publish", true)), List.of(), 1, true, false);
    when(products.find(any(), eq(Asset.METRIC_VIEW), eq(List.of("m1")))).thenReturn(References.EMPTY, references);
    when(products.guidance(references, "en")).thenReturn("One hidden reference. Clear the affected products.");
    String call = """
        {"calls":[{"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m1"},"input":{}}]}
        """;
    assertEquals(1, perform(MetricViewPanelOperations.DELETE_IMPACT_PATH, call).getJSONObject("data").getIntValue("total"));
    var impact = perform(MetricViewPanelOperations.DELETE_IMPACT_PATH, call).getJSONObject("data");
    assertEquals(4, impact.getIntValue("total"));
    assertTrue(impact.getString("summary").contains("Deletion will be refused"));
    assertTrue(impact.getString("summary").contains("One hidden reference"));
    var panel = impact.getJSONArray("objects").getJSONObject(1);
    assertEquals("platform:ProductPanel", panel.getJSONObject("target").getString("objectType"));
    assertEquals("Orders (p1)", panel.getString("label"));
    var projection = impact.getJSONArray("objects").getJSONObject(2);
    assertEquals("platform:ProductProjection", projection.getJSONObject("target").getString("objectType"));
    assertEquals("Publish (v1)", projection.getString("label"));
  }

  @Test
  void panelSaveBindsTheOwnerIdentityAndPreservesSubmittedFieldsAndPublicationArguments() throws Exception {
    MetricView stored = displayMetric();
    var function = new io.ontomato.dataengine.bean.function.Function();
    function.setId("f1");
    function.setOperation(io.ontomato.dataengine.bean.function.Function.OPERATION_READ);
    stored.setFunction(function);
    when(metricViewService.queryById("m1", "domain")).thenReturn(stored);
    when(authorizationPolicies.firstPublicationOptions(any(), any())).thenReturn(
        new io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOptions(
            Audience.self, "Access scope", "Help", "Policy", "No policies", true, List.of(),
            List.of(new ObjectPolicyCandidate("pol-1", "Reviewers"))));
    var selection = new Selection(Audience.policy, "pol-1");
    when(metricViewService.save(any(), eq("explanation"), eq("en"), eq(selection)))
        .thenAnswer(call -> call.getArgument(0));
    stubSubjects();

    var response = perform(MetricViewPanelOperations.SAVE_PATH, """
        {"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m1"},
         "input":{"values":{"name":"Should not be submitted","description":"Weekly revenue",
                           "publicationAccess":{"kind":"domain"},"explanationRef":null},
                  "submittedFields":["/description"],"publicationAccess":{"kind":"policy","policyId":"pol-1"},
                  "explanationRef":"explanation"}}""");
    assertEquals("success", response.getString("kind"), response.toJSONString());
    var data = response.getJSONObject("data");
    assertEquals("m1", data.getString("id"));
    assertEquals("Revenue", data.getString("name"));
    assertEquals("Weekly revenue", data.getString("description"));
    assertEquals("f1", data.getJSONObject("function").getString("id"));
  }

  @Test
  void panelSaveLocalizesIdErrorsForTheRequest() throws Exception {
    String draft = """
        {"target":{"kind":"draft"},"input":{"values":{"id":"m1"}}}""";
    String selected = """
        {"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m1"},
         "input":{"values":{"id":"m2"}}}""";
    assertIdError(draft, Locale.ENGLISH, "A new object cannot carry an id");
    assertIdError(draft, Locale.SIMPLIFIED_CHINESE, "新建对象不能包含 ID");
    assertIdError(selected, Locale.ENGLISH, "The values name another object");
    assertIdError(selected, Locale.SIMPLIFIED_CHINESE, "提交值中的 ID 指向另一个对象");
    verifyNoInteractions(metricViewService);
  }

  private void assertIdError(String body, Locale locale, String message) throws Exception {
    var response = perform(MetricViewPanelOperations.SAVE_PATH, body, 400, locale);
    assertEquals("refusal", response.getString("kind"));
    assertEquals("TARGET_ID_MISMATCH", response.getString("code"));
    assertEquals(message, response.getString("message"));
  }

  @Test
  void panelDeleteImpactUsesTheSelectedMetricsBindingsAndRequiresOwnerReadAccess() throws Exception {
    var first = displayMetric();
    first.setBindings(List.of(new MetricViewBinding(), new MetricViewBinding()));
    var second = new MetricView();
    second.setId("m2");
    second.setName("Orders");
    second.setBindings(List.of(new MetricViewBinding()));
    when(metricViewService.queryById("m1", "domain")).thenReturn(first);
    when(metricViewService.queryById("m2", "domain")).thenReturn(second);
    String call = """
        {"calls":[{"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m2"},"input":{}},
                  {"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m1"},"input":{}}]}""";
    var impact = perform(MetricViewPanelOperations.DELETE_IMPACT_PATH, call).getJSONObject("data");
    assertEquals(2, impact.getIntValue("total"));
    assertTrue(impact.getString("summary").contains("3"));
    assertEquals(List.of("m2", "m1"), impact.getJSONArray("objects").stream()
        .map(item -> JSONObject.from(item).getJSONObject("target").getString("primaryKey")).toList());

    var definitions = (CapabilityDefinitions) ReflectionTestUtils.getField(controller, "definitions");
    doThrow(new ResponseStatusException(HttpStatus.FORBIDDEN)).when(definitions).requireRead(any(), any());
    perform(MetricViewPanelOperations.DELETE_IMPACT_PATH, call, 403);
    verify(metricViewService, never()).delete(any(), any(), any());
  }

  @Test
  void panelMarkdownTrialSetsOnlyNamedParameterOverridesAndKeepsTheOwnerRefusal() throws Exception {
    stubTrialContext();
    var content = new MetricViewContent();
    content.setMd("| total |\n| 9 |");
    when(metricViewService.test(any(), eq("en"), eq(user), same(permission), eq(1), eq(ExecutionTarget.LIVE)))
        .thenReturn(content).thenThrow(new OwnerRefusal("PREVIEW_WRITE_FORBIDDEN", "DSL error at answer.steps"));
    String call = """
        {"input":{"draft":{"name":"Revenue","function":{"operation":"OPERATION_READ","parameters":[
          {"name":"year","type":"TYPE_NUMBER","value":2025},{"name":"region","type":"TYPE_STRING","value":"east"}]}},
          "parameters":{"year":null,"unknown":1}}}""";
    var response = perform(MetricViewPanelOperations.TEST_PATH, call);
    assertEquals("success", response.getString("kind"));
    var data = response.getJSONObject("data");
    assertEquals(JSONObject.of("kind", "markdown", "markdown", "| total |\n| 9 |"), data);
    var draft = ArgumentCaptor.forClass(MetricView.class);
    verify(metricViewService).test(draft.capture(), eq("en"), eq(user), same(permission), eq(1), eq(ExecutionTarget.LIVE));
    var parameters = draft.getValue().getFunction().getParameters();
    assertEquals(2, parameters.size());
    assertNull(parameters.getFirst().getValue());
    assertEquals("east", parameters.getLast().getValue());
    var refused = perform(MetricViewPanelOperations.TEST_PATH, call, 422);
    assertEquals("refusal", refused.getString("kind"));
    assertEquals("PREVIEW_WRITE_FORBIDDEN", refused.getString("code"));
  }

  @Test
  void panelExecutionTrialKeepsBindingParametersAndPartialJsonAndPropagatesPermissionDenial() throws Exception {
    stubTrialContext();
    var run = new PythonExecuteResult();
    run.setPartialQuery(JSONObject.of("rowLimit", 20000, "truncationHint", "Narrow the time range"));
    when(metricViewService.testExecute(any(), eq("b1"), eq(JSONObject.of("year", 2026)),
        eq("en"), eq(user), same(permission), eq(1), eq(ExecutionTarget.LIVE)))
        .thenReturn(new Object[]{JSONArray.of(JSONObject.of("total", 9)), run})
        .thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN));
    String call = """
        {"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m1"},
         "input":{"draft":{"id":"m1","name":"Revenue","function":{"operation":"OPERATION_READ"}},
                  "parameters":{"year":2026},"bindingId":"b1"}}""";
    var data = perform(MetricViewPanelOperations.TEST_EXECUTE_PATH, call).getJSONObject("data");
    assertEquals("json", data.getString("kind"));
    assertEquals(9, data.getJSONArray("value").getJSONObject(0).getIntValue("total"));
    assertEquals(20000, data.getJSONObject("truncation").getIntValue("rowLimit"));
    assertEquals("Narrow the time range", data.getJSONObject("truncation").getString("hint"));
    perform(MetricViewPanelOperations.TEST_EXECUTE_PATH, call, 403);
  }

  private void stubTrialContext() {
    var service = mock(BusinessConfigService.class);
    var config = mock(BusinessConfig.class);
    when(config.getDslCookerTimeout()).thenReturn(60000L);
    when(service.get("domain")).thenReturn(config);
    ReflectionTestUtils.setField(controller, "businessConfigService", service);
    when(executionScope.target(any(), eq(user), same(permission), eq(ExecutionTarget.LIVE))).thenReturn(ExecutionTarget.LIVE);
  }

  @Test
  void countsThroughTheSameListUrlWithoutHydratingTheList() throws Exception {
    when(metricViewService.count(eq("PUBLISHED"), isNull(), isNull(), eq("SYSTEM"), any())).thenReturn(3L);

    JSONObject body = perform("/metricView/queryList", """
        {"countOnly":true,"status":"PUBLISHED","origin":"SYSTEM"}""");

    assertTrue(body.getBooleanValue("success"));
    assertEquals(3, body.getJSONObject("data").getIntValue("total"));
    verify(metricViewService).count(eq("PUBLISHED"), isNull(), isNull(), eq("SYSTEM"),
        org.mockito.ArgumentMatchers.argThat(subject -> "domain".equals(subject.identity().domainId())));
    verify(metricViewService, never()).queryList(any(), any(), any(), any());
  }

  @Test
  void theListCarriesTheCreatorsAndReviewersDisplayNames() throws Exception {
    MetricView first = new MetricView();
    first.setId("m1");
    first.setName("Revenue");
    first.setStatus(MetricView.STATUS_PUBLISHED);
    first.setOrigin(MetricView.ORIGIN_USER);
    first.setCreatedBy("u1");
    first.setReviewedBy("u2");
    MetricView second = new MetricView();
    second.setId("m2");
    second.setName("Orders");
    second.setStatus(MetricView.STATUS_UNUSED);
    second.setOrigin(MetricView.ORIGIN_SYSTEM);
    second.setCreatedBy("u3");
    when(metricViewService.queryList(isNull(), isNull(), isNull(), eq("domain"))).thenReturn(List.of(first, second));
    when(subjectDirectory.displayNamesInDomain("domain", Set.of("u1", "u2", "u3")))
        .thenReturn(new HashMap<>(Map.of("u1", "Alice", "u2", "bob")));

    JSONObject body = perform("/metricView/queryList", "{}");

    JSONArray data = body.getJSONArray("data");
    assertEquals("Alice", data.getJSONObject(0).getString("createdByName"));
    assertEquals("bob", data.getJSONObject(0).getString("reviewedByName"));
    assertEquals("Revenue", data.getJSONObject(0).getString("name"));
    assertEquals(MetricView.STATUS_PUBLISHED, data.getJSONObject(0).getString("status"));
    assertEquals(MetricView.ORIGIN_USER, data.getJSONObject(0).getString("origin"));
    assertEquals("PanelForm.status.published", data.getJSONObject(0).getString("statusLabel"));
    assertEquals("PanelForm.origin.user", data.getJSONObject(0).getString("originLabel"));
    assertEquals("PanelForm.status.unused", data.getJSONObject(1).getString("statusLabel"));
    assertEquals("PanelForm.origin.system", data.getJSONObject(1).getString("originLabel"));
    assertTrue(data.getJSONObject(1).containsKey("createdByName"));
    assertNull(data.getJSONObject(1).get("createdByName"));
    assertNull(data.getJSONObject(1).get("reviewedByName"));
    verify(subjectDirectory).displayNamesInDomain("domain", Set.of("u1", "u2", "u3"));
    verify(subjectDirectory, never()).subjectsInDomain(any());
  }

  @Test
  void theListFiltersByOriginWhenProvided() throws Exception {
    MetricView userMetric = new MetricView();
    userMetric.setId("m1");
    userMetric.setName("Revenue");
    userMetric.setStatus(MetricView.STATUS_PUBLISHED);
    userMetric.setOrigin(MetricView.ORIGIN_USER);
    MetricView systemMetric = new MetricView();
    systemMetric.setId("m2");
    systemMetric.setName("System metric");
    systemMetric.setStatus(MetricView.STATUS_PUBLISHED);
    systemMetric.setOrigin(MetricView.ORIGIN_SYSTEM);
    when(metricViewService.queryList(eq(MetricView.STATUS_PUBLISHED), isNull(), isNull(), eq("domain")))
        .thenReturn(List.of(userMetric, systemMetric));

    JSONObject body = perform("/metricView/queryList", """
        {"status":"PUBLISHED","origin":"SYSTEM"}""");

    JSONArray data = body.getJSONArray("data");
    assertEquals(1, data.size());
    assertEquals("m2", data.getJSONObject(0).getString("id"));
  }

  @Test
  void aSingleReadCarriesTheCreatorsAndReviewersDisplayNames() throws Exception {
    when(metricViewService.queryById("m1", "domain")).thenReturn(displayMetric());
    stubSubjects();

    JSONObject body = perform("/metricView/queryById", """
        {"id":"m1"}""");

    JSONObject data = body.getJSONObject("data");
    assertEquals("Alice", data.getString("createdByName"));
    assertEquals("bob", data.getString("reviewedByName"));
    assertEquals("PanelForm.status.published", data.getString("statusLabel"));
    assertEquals("PanelForm.origin.user", data.getString("originLabel"));
  }

  @Test
  void aSaveReturnsTheCreatorsAndReviewersDisplayNames() throws Exception {
    when(metricViewService.save(any(), eq("en"))).thenReturn(displayMetric());
    stubSubjects();

    JSONObject body = perform("/metricView/save", """
        {"name":"Revenue","function":{"name":"calc","operation":"OPERATION_READ"}}""");

    JSONObject data = body.getJSONObject("data");
    assertEquals("Alice", data.getString("createdByName"));
    assertEquals("bob", data.getString("reviewedByName"));
    assertEquals("PanelForm.status.published", data.getString("statusLabel"));
    assertEquals("PanelForm.origin.user", data.getString("originLabel"));
  }

  @Test
  void aSaveThatNamesItsSubmittedFieldsKeepsEveryOtherSavedValue() throws Exception {
    MetricView stored = displayMetric();
    stored.setDescription("Monthly revenue");
    stored.setMatchQuestions(new java.util.HashSet<>(Set.of("revenue")));
    io.ontomato.dataengine.bean.function.Function function = new io.ontomato.dataengine.bean.function.Function();
    function.setId("f1");
    function.setName("revenue_query");
    function.setOperation(io.ontomato.dataengine.bean.function.Function.OPERATION_READ);
    function.setLogic("Sum the amounts");
    stored.setFunction(function);
    when(metricViewService.queryById("m1", "domain")).thenReturn(stored);
    when(metricViewService.save(any(), eq("en"))).thenReturn(displayMetric());
    stubSubjects();

    JSONObject body = perform("/metricView/save", """
        {"id":"m1","description":"Weekly revenue","submittedFields":["/description"]}""");

    assertTrue(body.getBooleanValue("success"), body.toJSONString());
    org.mockito.ArgumentCaptor<MetricView> saved = org.mockito.ArgumentCaptor.forClass(MetricView.class);
    verify(metricViewService).save(saved.capture(), eq("en"));
    assertEquals("m1", saved.getValue().getId());
    assertEquals("Revenue", saved.getValue().getName());
    assertEquals("Weekly revenue", saved.getValue().getDescription());
    assertEquals(Set.of("revenue"), saved.getValue().getMatchQuestions());
    assertEquals("revenue_query", saved.getValue().getFunction().getName());
    assertEquals("Sum the amounts", saved.getValue().getFunction().getLogic());

    when(metricViewService.queryById("gone", "domain")).thenReturn(null);
    JSONObject missing = perform("/metricView/save", """
        {"id":"gone","name":"x","submittedFields":["/name"]}""");
    assertEquals("METRIC_VIEW_NOT_FOUND", missing.getString("code"));
  }

  @Test
  void setStatusReportsEachItemAndRejectsAnEmptyListBeforeTheOwner() throws Exception {
    MetricView saved = new MetricView();
    saved.setId("m1");
    saved.setName("Revenue");
    saved.setStatus(MetricView.STATUS_PUBLISHED);
    when(metricViewService.setStatus(eq("domain"), anyList(), eq("PUBLISHED"), eq("en")))
        .thenReturn(List.of(
            new MetricViewService.StatusResult("m1", saved, null, null),
            new MetricViewService.StatusResult("m2", null, null, "MetricView read Function is missing or belongs to another domain"),
            new MetricViewService.StatusResult("m3", null,
                new OwnerRefusal("METRIC_VIEW_SYSTEM", "Cannot modify a system MetricView"), null)));

    JSONObject body = perform("/metricView/setStatus", """
        {"ids":["m1","m2","m3"],"status":"PUBLISHED"}""");

    assertTrue(body.getBooleanValue("success"));
    JSONArray items = body.getJSONObject("data").getJSONArray("items");
    assertEquals("success", items.getJSONObject(0).getString("outcome"));
    assertEquals("Revenue", items.getJSONObject(0).getJSONObject("data").getString("name"));
    assertEquals("failure", items.getJSONObject(1).getString("outcome"));
    assertFalse(items.getJSONObject(1).containsKey("code"));
    assertEquals("MetricView read Function is missing or belongs to another domain",
        items.getJSONObject(1).getJSONObject("error").getString("message"));
    assertEquals("refusal", items.getJSONObject(2).getString("outcome"));
    assertEquals("m3", items.getJSONObject(2).getString("id"));
    assertEquals("METRIC_VIEW_SYSTEM", items.getJSONObject(2).getString("code"));
    assertEquals("Cannot modify a system MetricView", items.getJSONObject(2).getJSONObject("error").getString("message"));
    verify(metricViewService).setStatus(eq("domain"), argThat(ids -> ids.equals(List.of("m1", "m2", "m3"))), eq("PUBLISHED"), eq("en"));

    clearInvocations(metricViewService);
    JSONObject rejected = perform("/metricView/setStatus", """
        {"ids":[],"status":"PUBLISHED"}""");
    assertFalse(rejected.getBooleanValue("success"));
    assertEquals("METRIC_VIEW_STATUS_INVALID", rejected.getString("code"));
    assertNotNull(rejected.getString("message"));
    verifyNoInteractions(metricViewService);
  }

  @Test
  void aRefusalIsAnEnvelopeCodeWhileAFailureKeepsAMessageOnly() throws Exception {
    when(metricViewService.save(any(), eq("en")))
        .thenThrow(new OwnerRefusal("METRIC_VIEW_SYSTEM", "Cannot modify a system MetricView"));
    JSONObject refused = perform("/metricView/save", """
        {"name":"Revenue","function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(refused.getBooleanValue("success"));
    assertEquals("METRIC_VIEW_SYSTEM", refused.getString("code"));
    assertEquals("Cannot modify a system MetricView", refused.getString("message"));

    when(metricViewService.save(any(), eq("en"))).thenThrow(new IllegalStateException("execution failed"));
    JSONObject failed = perform("/metricView/save", """
        {"name":"Revenue","function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(failed.getBooleanValue("success"));
    assertFalse(failed.containsKey("code"));
    assertEquals("execution failed", failed.getString("message"));
  }

  @Test
  void theSaveAndTestEndpointsRefuseARetiredTypeWithItsCode() throws Exception {
    JSONObject saved = perform("/metricView/save", """
        {"type":"STATIC","name":"Revenue","function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(saved.getBooleanValue("success"));
    assertEquals("METRIC_VIEW_TYPE_RETIRED", saved.getString("code"));

    JSONObject tested = perform("/metricView/test", """
        {"type":"STATIC","name":"Revenue","function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(tested.getBooleanValue("success"));
    assertEquals("METRIC_VIEW_TYPE_RETIRED", tested.getString("code"));
  }

  @Test
  void theSingleReadRefusesAMetricOutsideThisDomain() throws Exception {
    when(metricViewService.queryById("missing", "domain")).thenReturn(null);

    JSONObject body = perform("/metricView/queryById", """
        {"id":"missing"}""");

    assertFalse(body.getBooleanValue("success"));
    assertEquals("METRIC_VIEW_NOT_FOUND", body.getString("code"));
    assertEquals("MetricView.notFound", body.getString("message"));
  }

  @Test
  void theFormEndpointReportsAnOwnerRefusalWithItsCode() throws Exception {
    when(metricViewService.form(any(), eq("en"), any(SubjectContext.class)))
        .thenThrow(new OwnerRefusal("METRIC_VIEW_NOT_FOUND", "MetricView not found"));

    JSONObject body = perform("/metricView/form", """
        {"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"missing"},"changedField":null}""");

    assertFalse(body.getBooleanValue("success"));
    assertEquals("METRIC_VIEW_NOT_FOUND", body.getString("code"));
    assertEquals("MetricView not found", body.getString("message"));
    assertFalse(body.containsKey("fields"));
  }

  @Test
  void aDraftsFieldErrorsAreASuccessfulFormRead() throws Exception {
    JSONObject values = MetricViewForm.defaults();
    JSONObject description = MetricViewForm.describe(values,
        List.of(FormFields.error("/name", "required", "name is required")), null, "en", langService);
    when(metricViewService.form(any(), eq("en"), any(SubjectContext.class))).thenReturn(description);

    JSONObject body = perform("/metricView/form", """
        {"target":{"kind":"draft"},"values":{"name":""},"changedField":null}""");

    assertTrue(body.getBooleanValue("success"));
    JSONArray errors = body.getJSONObject("data").getJSONArray("errors");
    assertEquals(1, errors.size());
    assertEquals("/name", errors.getJSONObject(0).getString("field"));
    assertEquals("required", errors.getJSONObject(0).getString("code"));
    assertEquals("name is required", errors.getJSONObject(0).getString("message"));
  }

  @Test
  void aSaveRefusedAtAFieldCarriesTheFieldError() throws Exception {
    when(metricViewService.save(any(), eq("en"))).thenThrow(new OwnerFieldRefusal(
        "METRIC_VIEW_BINDING_INVALID", "/bindings", "invalid_object", "Binding 'First': Missing parameter: amount"));

    JSONObject body = perform("/metricView/save", """
        {"name":"Revenue","function":{"name":"calc","operation":"OPERATION_READ"}}""");

    assertFalse(body.getBooleanValue("success"));
    assertEquals("METRIC_VIEW_BINDING_INVALID", body.getString("code"));
    JSONArray errors = body.getJSONArray("errors");
    assertEquals(1, errors.size());
    assertEquals("/bindings", errors.getJSONObject(0).getString("field"));
    assertEquals("invalid_object", errors.getJSONObject(0).getString("code"));
    assertEquals("Binding 'First': Missing parameter: amount", errors.getJSONObject(0).getString("message"));

    String reason = "绑定“首项”缺少参数 amount";
    when(metricViewService.save(any(), argThat(lang -> Locale.SIMPLIFIED_CHINESE.equals(Locale.forLanguageTag(lang)))))
        .thenThrow(new OwnerFieldRefusal(
        "METRIC_VIEW_BINDING_INVALID", "/bindings", "invalid_object", reason));
    var panel = perform(MetricViewPanelOperations.SAVE_PATH, """
        {"target":{"kind":"draft"},"input":{"values":{"name":"Revenue",
         "function":{"name":"calc","operation":"OPERATION_READ"}}}}""", 200, Locale.SIMPLIFIED_CHINESE);
    assertEquals("refusal", panel.getString("kind"));
    assertEquals("METRIC_VIEW_BINDING_INVALID", panel.getString("code"));
    assertEquals(reason, panel.getString("message"));
    assertEquals(reason, panel.getJSONArray("errors").getJSONObject(0).getString("message"));
  }


  @Test
  void theFormEndpointReturnsTheOwnersDescription() throws Exception {
    when(metricViewService.form(any(), eq("en"), any(SubjectContext.class))).thenReturn(JSONObject.of(
        "values", JSONObject.of("name", "Revenue"), "fields", new JSONArray(), "save", JSONObject.of("path", "/metricView/save")));

    JSONObject body = perform("/metricView/form", """
        {"target":{"kind":"object","objectType":"platform:MetricView","primaryKey":"m1"},"changedField":null}""");

    assertTrue(body.getBooleanValue("success"));
    assertEquals("Revenue", body.getJSONObject("data").getJSONObject("values").getString("name"));
  }

  @Test
  void theDescriptionKeepsTheContractsNullOptionKeysThroughJackson() throws Exception {
    LangService langService = mock(LangService.class);
    when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));
    JSONObject values = MetricViewForm.defaults();
    values.getJSONObject("function").put("parameters",
        JSONArray.of(JSONObject.of("name", "amount", "type", "TYPE_NUMBER")));
    JSONObject description = MetricViewForm.describe(values, List.of(), null, "en", langService);
    when(metricViewService.form(any(), eq("en"), any(SubjectContext.class))).thenReturn(description);

    JSONObject body = perform("/metricView/form", """
        {"target":{"kind":"draft"},"changedField":null}""");

    JSONObject status = field(body.getJSONObject("data"), "/status");
    JSONObject option = status.getJSONObject("control").getJSONArray("options").getJSONObject(0);
    assertTrue(option.containsKey("description"));
    assertNull(option.get("description"));
    assertTrue(option.containsKey("disabledReason"));
    assertNull(option.get("disabledReason"));
    assertFalse(option.getBooleanValue("disabled"));
    JSONObject defaultItem = field(body.getJSONObject("data"), "/bindings")
        .getJSONObject("control").getJSONObject("defaultItem");
    assertTrue(defaultItem.getJSONObject("parameters").containsKey("amount"));
    assertNull(defaultItem.getJSONObject("parameters").get("amount"));
  }

  @Test
  void saveParsesPublicationAccessForPublishedMetricsAndValidatesPolicySelection() throws Exception {
    MetricView saved = displayMetric();
    when(metricViewService.save(any(), eq("en"), any(Selection.class))).thenReturn(saved);
    when(metricViewService.save(any(), eq("en"))).thenReturn(saved);
    var candidates = List.of(new ObjectPolicyCandidate("pol-1", "Finance Team"));
    when(authorizationPolicies.firstPublicationOptions(any(), any())).thenReturn(
        new io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOptions(
            Audience.self, "Access scope", "Help", "Policy", "No policies", true, List.of(), candidates));
    stubSubjects();

    // Domain scope with stale policyId normalizes cleanly to Selection(domain, null).
    JSONObject domainResp = perform("/metricView/save", """
        {"name":"Revenue","status":"PUBLISHED","publicationAccess":{"kind":"domain","policyId":"stale-id"},"function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertTrue(domainResp.getBooleanValue("success"));
    verify(metricViewService).save(any(), eq("en"), eq(new Selection(Audience.domain, null)));

    // Policy scope within candidates forwards Selection(policy, policyId).
    JSONObject policyResp = perform("/metricView/save", """
        {"name":"Revenue","status":"PUBLISHED","publicationAccess":{"kind":"policy","policyId":"pol-1"},"function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertTrue(policyResp.getBooleanValue("success"));
    verify(metricViewService).save(any(), eq("en"), eq(new Selection(Audience.policy, "pol-1")));

    // Non-policy-manager submitting policy is refused at the boundary.
    clearInvocations(metricViewService);
    when(authorizationPolicies.firstPublicationOptions(any(), any())).thenReturn(
        new io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOptions(
            Audience.self, "Access scope", "Help", "Policy", "No policies", false, List.of(), List.of()));
    JSONObject forbiddenPolicy = perform("/metricView/save", """
        {"name":"Revenue","status":"PUBLISHED","publicationAccess":{"kind":"policy","policyId":"pol-1"},"function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(forbiddenPolicy.getBooleanValue("success"));
    assertEquals("FIRST_PUBLICATION_POLICY_FORBIDDEN", forbiddenPolicy.getString("code"));
    verify(metricViewService, never()).save(any(), anyString(), any());

    // Restore policy manager capability for remaining validation assertions.
    when(authorizationPolicies.firstPublicationOptions(any(), any())).thenReturn(
        new io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOptions(
            Audience.self, "Access scope", "Help", "Policy", "No policies", true, List.of(), candidates));

    // Policy outside domain object-policy candidates is rejected on /publicationAccess/policyId via the shared validator.
    clearInvocations(metricViewService);
    JSONObject unknownPolicy = perform("/metricView/save", """
        {"name":"Revenue","status":"PUBLISHED","publicationAccess":{"kind":"policy","policyId":"pol-management"},"function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(unknownPolicy.getBooleanValue("success"));
    assertEquals("FIRST_PUBLICATION_POLICY_INVALID", unknownPolicy.getString("code"));
    assertEquals("/publicationAccess/policyId", unknownPolicy.getJSONArray("errors").getJSONObject(0).getString("field"));
    assertEquals("invalid_option", unknownPolicy.getJSONArray("errors").getJSONObject(0).getString("code"));
    assertEquals("PanelForm.publicationAccess.invalidPolicy", unknownPolicy.getJSONArray("errors").getJSONObject(0).getString("message"));
    verify(metricViewService, never()).save(any(), anyString(), any());

    // Missing policyId under policy scope returns field refusal on /publicationAccess/policyId.
    JSONObject missingPolicy = perform("/metricView/save", """
        {"name":"Revenue","status":"PUBLISHED","publicationAccess":{"kind":"policy","policyId":""},"function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(missingPolicy.getBooleanValue("success"));
    assertEquals("FIRST_PUBLICATION_POLICY_REQUIRED", missingPolicy.getString("code"));
    assertEquals("/publicationAccess/policyId", missingPolicy.getJSONArray("errors").getJSONObject(0).getString("field"));

    // Invalid kind returns field refusal on /publicationAccess/kind.
    JSONObject badKind = perform("/metricView/save", """
        {"name":"Revenue","status":"PUBLISHED","publicationAccess":{"kind":"team"},"function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertFalse(badKind.getBooleanValue("success"));
    assertEquals("FIRST_PUBLICATION_AUDIENCE_INVALID", badKind.getString("code"));
    assertEquals("/publicationAccess/kind", badKind.getJSONArray("errors").getJSONObject(0).getString("field"));

    // Non-published status ignores any leftover publicationAccess payload.
    JSONObject draftResp = perform("/metricView/save", """
        {"name":"Revenue","status":"PENDING_REVIEW","publicationAccess":{"kind":"policy","policyId":""},"function":{"name":"calc","operation":"OPERATION_READ"}}""");
    assertTrue(draftResp.getBooleanValue("success"));
    verify(metricViewService).save(any(), eq("en"));
  }

  private MetricView displayMetric() {
    MetricView metric = new MetricView();
    metric.setId("m1");
    metric.setName("Revenue");
    metric.setStatus(MetricView.STATUS_PUBLISHED);
    metric.setOrigin(MetricView.ORIGIN_USER);
    metric.setCreatedBy("u1");
    metric.setReviewedBy("u2");
    return metric;
  }

  private void stubSubjects() {
    when(subjectDirectory.displayNamesInDomain("domain", Set.of("u1", "u2")))
        .thenReturn(new HashMap<>(Map.of("u1", "Alice", "u2", "bob")));
  }

  private static JSONObject field(JSONObject form, String path) {
    for (Object item : form.getJSONArray("fields"))
      if (path.equals(((JSONObject) item).getString("path"))) return (JSONObject) item;
    throw new AssertionError("No field " + path);
  }

  private JSONObject perform(String path, String body) throws Exception {
    return perform(path, body, 200);
  }

  private JSONObject perform(String path, String body, int expectedStatus) throws Exception {
    return perform(path, body, expectedStatus, Locale.ENGLISH);
  }

  private JSONObject perform(String path, String body, int expectedStatus, Locale locale) throws Exception {
    var mvc = MockMvcBuilders.standaloneSetup(controller)
        .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
    var response = mvc.perform(post(path)
            .locale(locale)
            .contentType(MediaType.APPLICATION_JSON)
            .content(body))
        .andExpect(status().is(expectedStatus)).andReturn().getResponse();
    return JSON.parseObject(response.getContentAsString());
  }
}
