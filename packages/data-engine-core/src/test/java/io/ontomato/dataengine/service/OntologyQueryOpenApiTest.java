package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.networknt.schema.JsonSchemaFactory;
import com.networknt.schema.SpecVersion;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.controller.OntologyQueryController;
import io.ontomato.dataengine.controller.OntologyQueryErrors;
import io.ontomato.dataengine.dao.KnowledgeDao;
import io.ontomato.dataengine.dao.KnowledgeEntity;
import io.ontomato.dataengine.openapi.OntologyQueryOpenApi;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitionTestSupport;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.MediaType;
import org.springframework.http.converter.ResourceHttpMessageConverter;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class OntologyQueryOpenApiTest {
  private static final String API = "/ontology/query/";
  private static final String GATEWAY = "/api/data-query";
  private static final Path COMMITTED = Path.of("../../docs/openapi/ontology-query.json");
  private static final ObjectMapper JSON = new ObjectMapper();
  private static final JsonSchemaFactory SCHEMAS = JsonSchemaFactory.getInstance(SpecVersion.VersionFlag.V202012);
  private static final String DSL = """
      {"dsl":{"problem":"List the store names","answer":{"steps":[{
        "graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"store"}]}]},
        "output":{"to_user":true,"fields":[{"variable":"s","field":"name","as":"name"}]}
      }]}}}
      """;

  private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
  private final QueryAccessService.GrantUser user = new QueryAccessService.GrantUser("reader", "domain-a");
  private final MetricView metric = new MetricView();
  private MockMvc http;
  private JsonNode spec;

  @BeforeEach
  void queryBoundary() throws Exception {
    spec = JSON.readTree(Files.readAllBytes(COMMITTED));

    var permission = new UserDataPermission();
    permission.setFullData(true);
    when(identity.getCurrentUser()).thenReturn(user);
    when(identity.getCurrentUserDataPermission()).thenReturn(permission);

    var queryUser = new QueryAccessService.Access(user, permission, null, null, null).user();
    var admin = mock(AdminService.class);
    when(admin.getJSONRule(user.getDomainId())).thenReturn(Map.of(
        "datasetdesc", "Store directory",
        "classDef", List.of(Map.of("className", "store", "classDesc", "Stores", "attrs",
            List.of(Map.of("name", "name", "type", "varchar", "primaryKey", true))))));

    var analysis = QuerySourceAnalysis.empty();
    var rows = JSONArray.of(JSONObject.of("name", "Central"));
    var dsl = mock(DslService.class);
    when(dsl.executeV1(any(), any(), eq(queryUser))).thenReturn(
        JSONObject.of("data", JSONArray.of(JSONObject.of("answer", rows)), "sourceAnalysis", analysis));

    var knowledge = mock(KnowledgeDao.class);
    var article = new KnowledgeEntity();
    article.setKnowledgeID("directory");
    article.setKnowledgeTitle("Store directory");
    article.setKnowledgeText("Stores have a name.");
    when(knowledge.findKnowledge("store", 2, user.getDomainId())).thenReturn(List.of(article));

    var function = new Function();
    function.setOperation(Function.OPERATION_READ);
    function.setLogic("List the store names");
    function.setParameters(List.of());
    function.setFiles(List.of(new FunctionFile("main.py", "print(1)")));
    var returns = new ReturnDef();
    returns.setSourceAnalysis(analysis);
    function.setReturnDef(returns);
    metric.setId("stores");
    metric.setName("Store list");
    metric.setDomainId(user.getDomainId());
    metric.setStatus(MetricView.STATUS_PUBLISHED);
    metric.setFunction(function);
    metric.setBindings(List.of());
    metric.setWorkflowSource(new MetricView.WorkflowSource("active-workflow", 1, MetricView.WorkflowSource.Purpose.pending));

    var metrics = mock(MetricViewService.class);
    when(metrics.queryForRetrieval(user.getDomainId(), "store", null, null, 3)).thenReturn(List.of(metric));
    when(metrics.recall(eq("Which stores?"), eq(user.getDomainId()), anyDouble(), anyInt()))
        .thenReturn(List.of(new MetricRecall(metric.getId(), null, 0.6)));
    when(metrics.queryById(metric.getId(), user.getDomainId())).thenReturn(metric);
    when(metrics.requireExecutableForAccess(eq(metric.getId()), any())).thenReturn(metric);

    var ontology = new OntologyQueryService(admin, dsl, metrics, knowledge);
    ReflectionTestUtils.setField(ontology, "metricDefinitions",
        CapabilityDefinitionTestSupport.allowedDefinitions(user.getDomainId(), user.getId()));

    var parameters = new JSONObject();
    var subjectValues = mock(SubjectValueResolver.class);
    when(subjectValues.metricParameters(eq(metric), isNull(), isNull(), eq(queryUser))).thenReturn(parameters);
    var output = new QueryOutputService(null, null, ontology, null, subjectValues);
    var pending = mock(WorkflowPendingQuery.class);
    var execution = new PythonExecuteResult();
    when(pending.execute(anyString(), eq(metric), eq(parameters), any(), eq("en")))
        .thenReturn(new FunctionPackageExecution.Result(rows, analysis, parameters, execution));
    ReflectionTestUtils.setField(output, "pending", pending);

    var access = new QueryAccessService(identity, null, null);
    http = MockMvcBuilders.standaloneSetup(new OntologyQueryController(access, ontology, output, null))
        .setControllerAdvice(new OntologyQueryErrors())
        .setMessageConverters(new ResourceHttpMessageConverter(), new MappingJackson2HttpMessageConverter())
        .build();
  }

  @Test
  void buildArtifactMatchesTheReviewedContractAndOnlyIncludesTheApprovedOperations() throws Exception {
    var artifact = new ClassPathResource(OntologyQueryOpenApi.RESOURCE);
    assertArrayEquals(Files.readAllBytes(COMMITTED), artifact.getContentAsByteArray(),
        "Regenerate with ./mvnw -pl packages/data-engine-core process-classes and copy "
            + "target/classes/ontology-contracts/query-openapi.json from that module into docs/openapi/ontology-query.json");

    var approved = requests().stream().map(c -> GATEWAY + API + c.route()).collect(Collectors.toSet());
    approved.add(GATEWAY + API + "overview");
    var actual = new HashSet<String>();
    spec.get("paths").fieldNames().forEachRemaining(actual::add);
    assertEquals(approved, actual, "Only the approved ontology query routes belong in OpenAPI");

    var expectedAuthPaths = approved.stream().map(path -> path.substring(GATEWAY.length())).collect(Collectors.toSet());
    expectedAuthPaths.add("/openapi.json");
    assertEquals(expectedAuthPaths, OntologyQueryOpenApi.dataEnginePaths(),
        "Use API authentication failures for the contract and its download endpoint");
  }

  @Test
  void artifactIsServedOnlyToAnAuthenticatedQueryCaller() throws Exception {
    var response = http.perform(get("/openapi.json").header("X-API-Key", "test-key"))
        .andExpect(status().isOk())
        .andExpect(content().contentType(MediaType.APPLICATION_JSON))
        .andReturn().getResponse();
    assertArrayEquals(Files.readAllBytes(COMMITTED), response.getContentAsByteArray());
    verify(identity).requireQueryAccess();

    when(identity.getCurrentUser()).thenReturn(null);
    var rejected = http.perform(get("/openapi.json")).andExpect(status().isUnauthorized()).andReturn().getResponse();
    assertTrue(JSON.readTree(rejected.getContentAsByteArray()).isObject());
  }

  @Test
  void overviewReturnsTheDocumentedBody() throws Exception {
    var operation = operation("overview", "get");
    assertFalse(operation.has("requestBody"));
    var response = http.perform(get(API + "overview"))
        .andExpect(status().isOk())
        .andReturn().getResponse();
    var body = JSON.readTree(response.getContentAsByteArray());
    assertMatches(responseSchema(operation, "200"), body);
    assertEquals("store", body.at("/classes/0/name").textValue());
  }

  @Test
  void overviewRejectsTheWrongMethod() throws Exception {
    assertFalse(spec.get("paths").get(GATEWAY + API + "overview").has("post"));
    http.perform(post(API + "overview").contentType(MediaType.APPLICATION_JSON).content("{}"))
        .andExpect(status().isMethodNotAllowed());
  }

  @ParameterizedTest(name = "{0} accepts a valid request")
  @MethodSource("requests")
  void validRequestMatchesTheDocumentedRequestAndResponse(QueryCase query) throws Exception {
    var operation = operation(query.route(), "post");
    var request = query.valid().replace("<revision>", OntologyQueryService.revision(metric));
    assertMatches(operation.at("/requestBody/content/application~1json/schema"), JSON.readTree(request));
    var response = http.perform(post(API + query.route()).contentType(MediaType.APPLICATION_JSON).content(request))
        .andReturn().getResponse();
    assertEquals(200, response.getStatus(), () -> new String(response.getContentAsByteArray(), StandardCharsets.UTF_8));
    var body = JSON.readTree(response.getContentAsByteArray());
    assertMatches(responseSchema(operation, "200"), body);
    assertFalse(body.at(query.resultField()).isMissingNode(), body::toPrettyString);
  }

  @ParameterizedTest(name = "{0} rejects invalid parameters")
  @MethodSource("requests")
  void invalidRequestMatchesTheDocumentedError(QueryCase query) throws Exception {
    var operation = operation(query.route(), "post");
    assertFalse(SCHEMAS.getSchema(schemaWithReferences(
        operation.at("/requestBody/content/application~1json/schema"))).validate(JSON.readTree(query.invalid())).isEmpty());
    var response = http.perform(post(API + query.route()).contentType(MediaType.APPLICATION_JSON).content(query.invalid()))
        .andExpect(status().isBadRequest())
        .andReturn().getResponse();
    assertTrue(JSON.readTree(response.getContentAsByteArray()).isObject());
  }

  static List<QueryCase> requests() {
    return List.of(
        new QueryCase("schema", """
            {"classNames":["store"]}
            """, """
            {"classNames":[]}
            """, "/classes/0/attrs/0/name"),
        new QueryCase("distinct-values", """
            {"className":"store","attribute":"name","limit":10}
            """, """
            {"className":"store","attribute":"name","limit":0}
            """, "/values/0"),
        new QueryCase("execute-dsl", DSL, """
            {"dsl":{}}
            """, "/data/0/answer/0/name"),
        new QueryCase("knowledge/search", """
            {"query":"store","limit":2}
            """, """
            {"query":"store"}
            """, "/items/0/text"),
        new QueryCase("metrics/search", """
            {"query":"store","limit":2}
            """, """
            {"query":"store","limit":101}
            """, "/items/0/revision"),
        new QueryCase("metrics/recall", """
            {"question":"Which stores?"}
            """, """
            {"question":" "}
            """, "/items/0/id"),
        new QueryCase("metrics/execute", """
            {"id":"stores","revision":"<revision>"}
            """, """
            {"id":"stores"}
            """, "/rows/0/name"));
  }

  private JsonNode operation(String route, String method) {
    var operation = spec.get("paths").path(GATEWAY + API + route).path(method);
    assertFalse(operation.isMissingNode(), method + " " + route);
    return operation;
  }

  private JsonNode responseSchema(JsonNode operation, String status) {
    var response = operation.path("responses").path(status);
    if (response.has("$ref")) response = spec.at(response.get("$ref").textValue().substring(1));
    return response.at("/content/application~1json/schema");
  }

  private JsonNode schemaWithReferences(JsonNode schema) {
    var source = JSON.createObjectNode();
    source.set("components", spec.get("components"));
    source.put("$ref", schema.required("$ref").textValue());
    return source;
  }

  private void assertMatches(JsonNode schema, JsonNode value) {
    var errors = SCHEMAS.getSchema(schemaWithReferences(schema)).validate(value);
    assertEquals(Set.of(), errors, value::toPrettyString);
  }

  private record QueryCase(String route, String valid, String invalid, String resultField) {
    @Override
    public String toString() {
      return route;
    }
  }
}
