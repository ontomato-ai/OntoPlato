package io.ontomato.dataengine.service;

import io.ontomato.dataengine.service.sys.impl.MemberSubjectAttributeLookup;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.metricView.MetricViewBinding;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.FunctionCodeExplanationService.ExplainedFunction;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import io.ontomato.dataengine.service.agent.OntologyGenerationService;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

/** Regression tests for unified function dataset settlement, outputs/ path resolution, and pre-model fail-fast checks. */
class MetricSettlementServiceTest {
  private MetricViewService metrics;
  private OntologyQueryService ontology;
  private OntologyGenerationService generation;
  private SubjectValueResolver subjects;
  private MemberSubjectAttributeLookup memberSubjects;
  private CapabilityDefinitions definitions;
  private MetricSettlementService service;
  private User user;

  private static final String MAIN_PY = "# ontomato-python:2\nimport json\nprint(json.dumps({\"answer\": [{\"value\": 1291}]}))\n";
  private static final String QUERY_JSON = "{\"answer\":{\"steps\":[{\"graph\":{\"patterns\":[]}}]}}";

  @BeforeEach
  void setup() {
    metrics = mock(MetricViewService.class);
    ontology = mock(OntologyQueryService.class);
    generation = mock(OntologyGenerationService.class);
    memberSubjects = mock(MemberSubjectAttributeLookup.class);
    subjects = new SubjectValueResolver(memberSubjects);
    definitions = mock(CapabilityDefinitions.class);
    service = new MetricSettlementService(metrics, ontology, generation, subjects);
    ReflectionTestUtils.setField(service, "definitions", definitions);
    user = mock(User.class);
    when(user.getId()).thenReturn("u-1");
    when(user.getDomainId()).thenReturn("domain-a");
  }

  @Test
  void resolveOutputFileAcceptsBothPrefixedAndPackageRelativePathsPinnedUnderOutputs() {
    var prefixed = OntologyGenerationService.resolveOutputFile("outputs/main.py");
    assertEquals("main.py", prefixed.packagePath());
    assertEquals("outputs/main.py", prefixed.artifactPath());

    var nestedPrefixed = OntologyGenerationService.resolveOutputFile("outputs/queries/org_all.json");
    assertEquals("queries/org_all.json", nestedPrefixed.packagePath());
    assertEquals("outputs/queries/org_all.json", nestedPrefixed.artifactPath());

    var bare = OntologyGenerationService.resolveOutputFile("main.py");
    assertEquals("main.py", bare.packagePath());
    assertEquals("outputs/main.py", bare.artifactPath());

    var nestedBare = OntologyGenerationService.resolveOutputFile("queries/org_all.json");
    assertEquals("queries/org_all.json", nestedBare.packagePath());
    assertEquals("outputs/queries/org_all.json", nestedBare.artifactPath());
  }

  @Test
  void resolveOutputFileRejectsTraversalAbsoluteReservedAndEmptyPathsWith422() {
    for (Object invalid : new Object[] {
        null, "", "   ", 123, "outputs/", "/etc/passwd", "../secret.py",
        "outputs/../secret.py", "./main.py", "outputs/./main.py",
        "query_runtime.py", "outputs/query_runtime.py", "_uploads/a.txt", "outputs/_uploads/a.txt"
    }) {
      AgentHttpException ex = assertThrows(
          AgentHttpException.class,
          () -> OntologyGenerationService.resolveOutputFile(invalid),
          "Expected 422 for " + invalid);
      assertEquals(422, ex.status());
      assertEquals("INVALID_RESULT_PATH", ex.code());
    }
  }

  @Test
  void settlesUnifiedFilesDatasetIntoAdoptedMetricCandidate() throws Exception {
    var delivered = mock(OntologyGenerationService.Generation.class);
    when(delivered.result()).thenReturn(JSONObject.of(
        "kind", "create",
        "name", "Active Staff By College",
        "logic", "Count active staff grouped by college",
        "parameters", new JSONArray(),
        "columnLabels", JSONObject.of("value", "Active Staff"),
        "files", JSONArray.of(
            JSONObject.of("path", "main.py", "content", MAIN_PY),
            JSONObject.of("path", "queries/org_all.json", "content", QUERY_JSON))));
    when(delivered.settle(any())).thenAnswer(call -> {
      OntologyGenerationService.Work<?> work = call.getArgument(0);
      return work.run();
    });
    var promptCaptor = ArgumentCaptor.forClass(String.class);
    when(generation.settleMetricView(eq("biz-1"), promptCaptor.capture(), eq("zh-CN"), eq("domain-a")))
        .thenReturn(delivered);

    when(metrics.generateFromFunction(any())).thenAnswer(call -> {
      Function fn = call.getArgument(0);
      MetricView mv = new MetricView();
      mv.setName(fn.getName());
      mv.setFunction(fn);
      mv.setDomainId(fn.getDomainId());
      mv.setStatus(MetricView.STATUS_PENDING_REVIEW);
      return mv;
    });
    when(metrics.saveAdoptedCandidate(any(), eq(user), eq("zh-CN"))).thenAnswer(call -> {
      MetricView mv = call.getArgument(0);
      mv.setId("metric-adopted-1");
      return mv;
    });

    JSONObject input = JSONObject.of(
        "question", "Count active staff by college",
        "recipe", JSONObject.of(
            "kind", "files",
            "files", JSONArray.of(
                JSONObject.of("path", "main.py", "content", MAIN_PY),
                JSONObject.of("path", "queries/org_all.json", "content", QUERY_JSON)),
            "parameters", new JSONObject()),
        "outputShape", JSONObject.of("cardKind", "metric"));

    JSONObject settled = service.settle("biz-1", input, user, "zh-CN", true, null, work -> work.run());

    assertEquals("metric-adopted-1", settled.getString("metricId"));
    assertEquals(MetricView.STATUS_PENDING_REVIEW, settled.getString("status"));
    assertEquals("Active Staff By College", settled.getString("name"));
    assertTrue(promptCaptor.getValue().contains("outputs/main.py"),
        "Settlement prompt must explicitly show outputs/ prefix for filePaths");
    verify(definitions).require(any(), eq(io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.METRIC)));
    verify(metrics).saveAdoptedCandidate(any(), eq(user), eq("zh-CN"));
    verify(delivered).close();
  }

  @Test
  void failsFastBeforeModelWhenMetricCreatePermissionIsDenied() {
    doThrow(new AgentHttpException(403, "CREATE_FORBIDDEN", "Create forbidden"))
        .when(definitions).require(any(), eq(io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.METRIC)));

    JSONObject input = JSONObject.of(
        "question", "Count active staff by college",
        "recipe", JSONObject.of(
            "kind", "files",
            "files", JSONArray.of(JSONObject.of("path", "main.py", "content", MAIN_PY)),
            "parameters", new JSONObject()));

    AgentHttpException denied = assertThrows(AgentHttpException.class, () ->
        service.settle("biz-2", input, user, "zh-CN", true, null, work -> work.run()));
    assertEquals(403, denied.status());
    assertEquals("CREATE_FORBIDDEN", denied.code());
    verifyNoInteractions(generation);
  }

  @Test
  void failsFastBeforeModelWhenRecipeIsInvalid() {
    JSONObject blankPython = JSONObject.of(
        "question", "Count staff",
        "recipe", JSONObject.of("kind", "python", "code", "   "));
    assertThrows(IllegalArgumentException.class, () ->
        service.settle("biz-3", blankPython, user, "zh-CN", true, null, work -> work.run()));

    JSONObject emptyFiles = JSONObject.of(
        "question", "Count staff",
        "recipe", JSONObject.of("kind", "files", "files", new JSONArray()));
    assertThrows(IllegalArgumentException.class, () ->
        service.settle("biz-4", emptyFiles, user, "zh-CN", true, null, work -> work.run()));

    JSONObject missingMetricId = JSONObject.of(
        "question", "Count staff",
        "recipe", JSONObject.of("kind", "metric", "revision", "r1", "parameters", new JSONObject()));
    assertThrows(AgentHttpException.class, () ->
        service.settle("biz-5", missingMetricId, user, "zh-CN", true, null, work -> work.run()));

    verifyNoInteractions(generation, ontology);
  }

  @Test
  void directSettlementReusesVerifiedServerSourceAnalysisWithoutAgentOrModel() throws Exception {
    var explanationService = mock(FunctionCodeExplanationService.class);
    var retrievalStore = mock(OntologyAgentStore.class);
    var queryJobs = mock(QueryJobService.class);
    ReflectionTestUtils.setField(service, "explanationService", explanationService);
    ReflectionTestUtils.setField(service, "retrievalStore", retrievalStore);
    ReflectionTestUtils.setField(service, "queryJobs", queryJobs);

    String receiptId = UUID.randomUUID().toString();
    String outputId = UUID.randomUUID().toString();
    List<FunctionFile> files = FunctionPackage.accept(List.of(
        new FunctionFile("main.py", MAIN_PY),
        new FunctionFile("queries/org_all.json", QUERY_JSON)), List.of(), "zh-CN");
    String hash = FunctionPackage.hash(files);
    JSONObject serverLabels = JSONObject.of("value", "Active Staff (Server)");
    JSONObject serverSourceAnalysis = sampleSourceAnalysis("value", "Active Staff (Server)");

    when(retrievalStore.rows(contains("ontology_retrieval_outputs"), eq(UUID.fromString(receiptId)), eq("domain-a"), eq("u-1")))
        .thenReturn(List.of(JSONObject.of("output_id", outputId, "request", JSONObject.of("title", "Server Dataset Title"))));
    when(queryJobs.get(outputId, user, "output")).thenReturn(JSONObject.of(
        "status", "completed",
        "result", JSONObject.of(
            "recipe", JSONObject.of(
                "kind", "files",
                "files", QuerySourceSnapshot.filesJson(files),
                "parameters", new JSONObject(),
                "columnLabels", serverLabels,
                "filesSha256", hash),
            "sourceAnalysis", serverSourceAnalysis)));

    var owner = new Owner("u-1", "domain-a");
    BusinessMeaning emptyMeaning = new BusinessMeaning();
    emptyMeaning.setOperations(List.of());
    emptyMeaning.setNegativeEffect("");
    when(explanationService.acceptVerifiedReadSourceAnalysis(
        eq(files), eq(List.of()), eq(serverSourceAnalysis), eq(serverLabels), eq(owner), eq("zh-CN")))
        .thenReturn(new ExplainedFunction("exp-ref-1", null, emptyMeaning, serverSourceAnalysis, hash, Function.EXPLANATION_VERSION));

    when(metrics.generateFromFunction(any())).thenAnswer(call -> {
      Function fn = call.getArgument(0);
      MetricView mv = new MetricView();
      mv.setName(fn.getName());
      mv.setFunction(fn);
      mv.setDomainId(fn.getDomainId());
      mv.setStatus(MetricView.STATUS_PENDING_REVIEW);
      return mv;
    });
    var savedMetricCaptor = ArgumentCaptor.forClass(MetricView.class);
    when(metrics.saveAdoptedCandidate(savedMetricCaptor.capture(), eq(user), eq("exp-ref-1"), eq("zh-CN"))).thenAnswer(call -> {
      MetricView mv = call.getArgument(0);
      mv.setId("metric-direct-1");
      return mv;
    });

    JSONObject input = JSONObject.of(
        "mode", "direct",
        "title", "College Staff Table",
        "question", "Count active staff by college",
        "receiptId", receiptId,
        "recipe", JSONObject.of(
            "kind", "files",
            "files", QuerySourceSnapshot.filesJson(files),
            "parameters", new JSONObject(),
            "columnLabels", JSONObject.of("value", "Tampered Client Label")));

    JSONObject settled = service.settle("biz-direct-1", input, user, "zh-CN", true, null, work -> work.run());

    assertEquals("metric-direct-1", settled.getString("metricId"));
    assertEquals("verified_source_reuse", settled.getString("settlementPath"));
    // Server columnLabels win over client-supplied labels.
    assertEquals(serverLabels, savedMetricCaptor.getValue().getFunction().getReturnDef().getColumnLabels());
    verify(explanationService, never()).explainDraft(any(), any(), any(), any(), any(), any());
    verifyNoInteractions(generation);
  }

  @Test
  void directSettlementFallsBackToSingleExplainDraftOnHashMismatchOrReadinessFailure() throws Exception {
    var explanationService = mock(FunctionCodeExplanationService.class);
    var retrievalStore = mock(OntologyAgentStore.class);
    var queryJobs = mock(QueryJobService.class);
    ReflectionTestUtils.setField(service, "explanationService", explanationService);
    ReflectionTestUtils.setField(service, "retrievalStore", retrievalStore);
    ReflectionTestUtils.setField(service, "queryJobs", queryJobs);

    String receiptId = UUID.randomUUID().toString();
    String outputId = UUID.randomUUID().toString();
    List<FunctionFile> clientFiles = FunctionPackage.accept(List.of(new FunctionFile("main.py", MAIN_PY)), List.of(), "en");
    List<FunctionFile> differentServerFiles = FunctionPackage.accept(
        List.of(new FunctionFile("main.py", MAIN_PY + "# changed\n")), List.of(), "en");

    when(retrievalStore.rows(contains("ontology_retrieval_outputs"), eq(UUID.fromString(receiptId)), eq("domain-a"), eq("u-1")))
        .thenReturn(List.of(JSONObject.of("output_id", outputId, "request", new JSONObject())));
    when(queryJobs.get(outputId, user, "output")).thenReturn(JSONObject.of(
        "status", "completed",
        "result", JSONObject.of(
            "recipe", JSONObject.of(
                "kind", "files",
                "files", QuerySourceSnapshot.filesJson(differentServerFiles),
                "parameters", new JSONObject(),
                "filesSha256", FunctionPackage.hash(differentServerFiles)),
            "sourceAnalysis", sampleSourceAnalysis("value", "Value"))));

    var owner = new Owner("u-1", "domain-a");
    when(explanationService.explainDraft(eq(Function.OPERATION_READ), eq(clientFiles), eq(List.of()), any(), eq(owner), eq("en")))
        .thenReturn(new ExplainedFunction("fallback-ref", new JSONArray(), new BusinessMeaning(),
            sampleSourceAnalysis("value", "Value"), FunctionPackage.hash(clientFiles), Function.EXPLANATION_VERSION));
    when(metrics.generateFromFunction(any())).thenAnswer(call -> {
      Function fn = call.getArgument(0);
      MetricView mv = new MetricView();
      mv.setName(fn.getName());
      mv.setFunction(fn);
      mv.setDomainId(fn.getDomainId());
      mv.setStatus(MetricView.STATUS_PENDING_REVIEW);
      return mv;
    });
    when(metrics.saveAdoptedCandidate(any(), eq(user), eq("fallback-ref"), eq("en"))).thenAnswer(call -> {
      MetricView mv = call.getArgument(0);
      mv.setId("metric-fallback-1");
      return mv;
    });

    JSONObject input = JSONObject.of(
        "mode", "direct",
        "question", "Count staff",
        "receiptId", receiptId,
        "recipe", JSONObject.of(
            "kind", "files",
            "files", QuerySourceSnapshot.filesJson(clientFiles),
            "parameters", new JSONObject(),
            "columnLabels", JSONObject.of("value", "Value")));

    JSONObject settled = service.settle("biz-fallback-1", input, user, "en", true, null, work -> work.run());
    assertEquals("metric-fallback-1", settled.getString("metricId"));
    assertEquals("fallback_explain", settled.getString("settlementPath"));
    verify(explanationService, never()).acceptVerifiedReadSourceAnalysis(any(), any(), any(), any(), any(), any());
    verify(explanationService).explainDraft(eq(Function.OPERATION_READ), eq(clientFiles), eq(List.of()), any(), eq(owner), eq("en"));
    verifyNoInteractions(generation);
  }

  @Test
  void directSettlementReusesSameUserSameDomainReadyAdoptedCandidate() throws Exception {
    List<FunctionFile> files = FunctionPackage.accept(List.of(new FunctionFile("main.py", MAIN_PY)), List.of(), "en");
    String hash = FunctionPackage.hash(files);
    Function existingFn = new Function();
    existingFn.setOperation(Function.OPERATION_READ);
    existingFn.setDomainId("domain-a");
    existingFn.setFiles(files);
    existingFn.setParameters(List.of());
    existingFn.setCodeHash(hash);
    existingFn.setExplanationVersion(Function.EXPLANATION_VERSION);
    BusinessMeaning meaning = new BusinessMeaning();
    meaning.setOperations(List.of());
    meaning.setNegativeEffect("");
    existingFn.setBusinessMeaning(meaning);
    ReturnDef ret = new ReturnDef();
    ret.setIsVoid(false);
    ret.setSourceAnalysis(sampleSourceAnalysis("value", "Value"));
    ret.setColumnLabels(JSONObject.of("value", "Value"));
    existingFn.setReturnDef(ret);

    MetricView existing = new MetricView();
    existing.setId("metric-reused-candidate");
    existing.setName("Staff Count");
    existing.setDomainId("domain-a");
    existing.setCreatedBy("u-1");
    existing.setStatus(MetricView.STATUS_PENDING_REVIEW);
    existing.setAdopted(true);
    existing.setFunction(existingFn);

    when(metrics.findAdoptedCandidatesByCreatorAndCodeHash("domain-a", "u-1", hash)).thenReturn(List.of(existing));

    JSONObject input = JSONObject.of(
        "mode", "direct",
        "question", "Count staff",
        "recipe", JSONObject.of(
            "kind", "files",
            "files", QuerySourceSnapshot.filesJson(files),
            "parameters", new JSONObject(),
            "columnLabels", JSONObject.of("value", "Value")));

    JSONObject settled = service.settle("biz-reuse-1", input, user, "en", true, null, work -> work.run());
    assertEquals("metric-reused-candidate", settled.getString("metricId"));
    assertEquals("candidate_reuse", settled.getString("settlementPath"));
    verify(metrics, never()).saveAdoptedCandidate(any(), any(), any());
    verify(metrics, never()).saveAdoptedCandidate(any(), any(), any(), any());
    verifyNoInteractions(generation);
  }

  @Test
  void settlesPublishedMetricWithRestoredChartParametersOrItsOwnedDatasetBinding() throws Exception {
    when(memberSubjects.supportedAccountFields()).thenReturn(List.of("id"));
    when(memberSubjects.attribute(any(User.class), eq("account"), eq("id"))).thenReturn("u-1");
    var access = personalAccess();
    var function = new Function();
    var owner = new Parameter();
    owner.setName("owner");
    owner.setType(Parameter.TYPE_STRING);
    owner.setValue("{{account.id}}");
    var year = new Parameter();
    year.setName("year");
    year.setType(Parameter.TYPE_NUMBER);
    function.setParameters(List.of(owner, year));
    var metric = new MetricView();
    metric.setId("published");
    metric.setName("Published");
    metric.setStatus(MetricView.STATUS_PUBLISHED);
    metric.setFunction(function);
    var binding = new MetricViewBinding();
    binding.setId("binding");
    binding.setParameters(JSONObject.of("owner", "{{account.id}}", "year", 2025));
    metric.setBindings(List.of(binding));
    var revision = OntologyQueryService.revision(metric);
    when(ontology.metric(eq("published"), eq(revision), same(access))).thenReturn(metric);
    var recipe = JSONObject.of("kind", "metric", "metricId", "published", "revision", revision,
        "parameters", JSONObject.of("owner", "resolved-by-dataset", "year", 2026));
    var result = service.settlePersonalInTransaction(JSONObject.of("recipe", recipe), access, "en");
    assertEquals(new MetricSettlementService.PersonalMetric("published", revision,
        JSONObject.of("owner", "{{account.id}}", "year", 2026)), result);

    recipe.put("bindingId", "binding");
    var bound = service.settlePersonalInTransaction(JSONObject.of("recipe", recipe), access, "en");
    assertEquals(new MetricSettlementService.PersonalMetric("published", revision, binding.getParameters()), bound);
    verify(ontology, times(2)).authorizeMetricInputs(metric, access);
    verifyNoInteractions(metrics, generation);
  }

  @Test
  void personalProgramRejectsMissingReceiptWithoutExplainingDraft() throws Exception {
    var explanation = mock(FunctionCodeExplanationService.class);
    ReflectionTestUtils.setField(service, "explanationService", explanation);
    var error = assertThrows(org.springframework.web.server.ResponseStatusException.class,
        () -> service.settlePersonalInTransaction(JSONObject.of("recipe",
            JSONObject.of("kind", "files", "filesSha256", "hash", "code", MAIN_PY)), personalAccess(), "en"));
    assertEquals(422, error.getStatusCode().value());
    verifyNoInteractions(explanation, metrics, generation);
  }

  @Test
  void personalProgramWithVerifiedEmptyRowsKeepsSeparateParameterSemantics() throws Exception {
    var explanation = mock(FunctionCodeExplanationService.class);
    var retrieval = mock(OntologyAgentStore.class);
    var jobs = mock(QueryJobService.class);
    var metricRows = mock(io.ontomato.dataengine.dao.MetricViewDao.class);
    var functionRows = mock(io.ontomato.dataengine.dao.FunctionDao.class);
    ReflectionTestUtils.setField(service, "explanationService", explanation);
    ReflectionTestUtils.setField(service, "retrievalStore", retrieval);
    ReflectionTestUtils.setField(service, "queryJobs", jobs);
    ReflectionTestUtils.setField(service, "metricRows", metricRows);
    ReflectionTestUtils.setField(service, "functionRows", functionRows);
    var access = personalAccess();
    var files = List.of(new FunctionFile("main.py", MAIN_PY));
    var hash = FunctionPackage.hash(files);
    var graph = sampleSourceAnalysis("value", "Value");
    var labels = JSONObject.of("value", "Value");
    when(explanation.acceptVerifiedReadSourceAnalysis(eq(files), anyList(), eq(graph), eq(labels), any(), eq("en")))
        .thenReturn(new ExplainedFunction("verified", null, new BusinessMeaning(), graph, hash, Function.EXPLANATION_VERSION));
    when(metrics.generateFromFunction(any())).thenAnswer(call -> {
      Function function = call.getArgument(0);
      var metric = new MetricView();
      metric.setFunction(function);
      metric.setName(function.getName());
      metric.setDomainId(function.getDomainId());
      return metric;
    });
    var saved = new java.util.ArrayList<MetricView>();
    when(metricRows.personalCandidates("domain-a", "u-1", hash)).thenAnswer(call -> saved.stream()
        .map(metric -> new Object[]{metric, metric.getFunction().getId()}).toList());
    when(metricRows.save(any())).thenAnswer(call -> {
      MetricView metric = call.getArgument(0);
      metric.setId("metric-" + saved.size());
      metric.getFunction().setId("function-" + saved.size());
      saved.add(metric);
      return metric;
    });
    when(functionRows.queryPersonal(any(), eq("domain-a"), eq("u-1"))).thenAnswer(call -> saved.stream()
        .map(MetricView::getFunction).filter(function -> function.getId().equals(call.getArgument(0))).findFirst().orElseThrow());

    List<String> ids = new java.util.ArrayList<>();
    for (String warehouse : List.of("A", "B", "A")) {
      String id = UUID.randomUUID().toString();
      when(retrieval.rows(contains("ontology_retrieval_outputs"), eq(UUID.fromString(id)), eq("domain-a"),
          eq("u-1"))).thenReturn(List.of(JSONObject.of("output_id", id)));
      when(jobs.get(eq(id), any(User.class), eq("output"))).thenReturn(JSONObject.of("status", "completed", "result",
          JSONObject.of("rows", new JSONArray(), "sourceAnalysis", graph, "recipe", JSONObject.of(
              "kind", "files", "files", QuerySourceSnapshot.filesJson(files), "filesSha256", hash,
              "parameters", JSONObject.of("warehouse", warehouse), "columnLabels", labels))));
      ids.add(service.settlePersonalInTransaction(JSONObject.of("receiptId", id, "recipe",
          JSONObject.of("kind", "files", "filesSha256", hash)), access, "en").metricId());
    }
    assertEquals(List.of("metric-0", "metric-1", "metric-0"), ids);
    assertEquals(List.of("A", "B"), saved.stream()
        .map(metric -> MetricViewBindings.values(metric.getFunction()).getString("warehouse")).toList());
    assertTrue(saved.stream().allMatch(metric -> metric.isPersonal() && metric.getFunction().isPersonal()
        && !metric.getFunction().isPublished()));
    verify(explanation, never()).explainDraft(any(), any(), any(), any(), any(), any());
  }

  private QueryAccessService.Access personalAccess() {
    return new QueryAccessService.Access(user, null, null, null, null, List.of(), ExecutionTarget.LIVE, null, null,
        io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit.UNRESTRICTED, "tk", true);
  }

  private static JSONObject sampleSourceAnalysis(String key, String label) {
    List<Map<String, Object>> schema = List.of(Map.of(
        "className", "org",
        "showName", "Org",
        "attrs", List.of(Map.of("name", "id", "showName", "ID", "enable", true))));
    JSONArray outputCols = JSONArray.of(JSONObject.of(
        "key", key,
        "transform", "identity",
        "sources", JSONArray.of(JSONObject.of("className", "org", "attrName", "id", "use", "detail"))));
    return FunctionPackage.toSourceAnalysis(outputCols, JSONObject.of(key, label), schema);
  }
}
