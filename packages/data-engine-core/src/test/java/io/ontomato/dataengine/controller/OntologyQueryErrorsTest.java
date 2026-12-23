package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.dao.KnowledgeDao;
import io.ontomato.dataengine.dao.VectorRebuildState;
import io.ontomato.dataengine.dao.VectorRebuildStateDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.DslService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.MetricViewService;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.QueryJobService;
import io.ontomato.dataengine.service.QueryOutputService;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.vector.VectorRebuildTracker;
import io.ontomato.dataengine.service.vector.VectorRetrievalGate;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class OntologyQueryErrorsTest {
  private static final String DOMAIN = "domain-a";
  private static final String KNOWLEDGE_SEARCH = "/ontology/query/knowledge/search";
  private static final String METRICS_RECALL = "/ontology/query/metrics/recall";

  @Test
  void unconfiguredEmbeddingModelReturns422ModelNotConfiguredOnKnowledgeSearchAndMetricsRecall()
      throws Exception {
    var runtime = mock(AgentRuntimeClient.class);
    when(runtime.json(eq(DOMAIN), eq("embedding-selection"), eq("/v1/models/options"), eq("GET"), any(), any()))
        .thenReturn(JSONObject.of("embeddingModel", null, "models", new JSONArray()));
    var gate = new VectorRetrievalGate();
    ReflectionTestUtils.setField(gate, "embeddingService", new EmbeddingService(runtime));
    ReflectionTestUtils.setField(gate, "stateDao", mock(VectorRebuildStateDao.class));
    ReflectionTestUtils.setField(gate, "rebuildTracker", new VectorRebuildTracker());

    var harness = harness((language, key) -> key);
    when(harness.knowledgeDao.findKnowledge(anyString(), anyInt(), eq(DOMAIN)))
        .thenAnswer(call -> gate.read(DOMAIN, List::of));
    when(harness.metrics.recall(anyString(), eq(DOMAIN), anyDouble(), anyInt()))
        .thenAnswer(call -> gate.read(DOMAIN, List::of));

    for (var endpoint : List.of(
        Map.entry(KNOWLEDGE_SEARCH, "{\"query\":\"return policy\",\"limit\":5}"),
        Map.entry(METRICS_RECALL, "{\"question\":\"monthly revenue\"}"))) {
      var body = harness.mvc.perform(post(endpoint.getKey())
              .contentType(MediaType.APPLICATION_JSON)
              .content(endpoint.getValue()))
          .andExpect(status().isUnprocessableEntity())
          .andExpect(jsonPath("$.error.code").value("MODEL_NOT_CONFIGURED"))
          .andExpect(jsonPath("$.error.message").value("No embedding model is configured"))
          .andReturn().getResponse().getContentAsString();
      var parsed = JSON.parseObject(body);
      assertEquals(Set.of("error"), parsed.keySet());
      assertEquals(Set.of("code", "message"), parsed.getJSONObject("error").keySet());
    }
  }

  @Test
  void vectorNotReadyReturns409VectorNotReadyWithLocalizedMessage() throws Exception {
    var config = mock(BusinessConfig.class);
    when(config.getLang()).thenReturn("en");
    var configs = mock(BusinessConfigService.class);
    when(configs.get(DOMAIN)).thenReturn(config);
    var state = mock(VectorRebuildState.class);
    when(state.getStatus()).thenReturn(VectorRebuildState.Status.PENDING);
    var gate = spy(new VectorRetrievalGate());
    doReturn(state).when(gate).effectiveState(DOMAIN);
    var zhMessage = "Vector rebuild required (zh-CN)";
    var enMessage = "Vector search is paused.";
    var messages = mock(LangService.class);
    when(messages.get("en", "Vector.rebuildRequired")).thenReturn(enMessage);
    when(messages.get("zh-CN", "Vector.rebuildRequired")).thenReturn(zhMessage);
    ReflectionTestUtils.setField(gate, "businessConfigService", configs);
    ReflectionTestUtils.setField(gate, "langService", messages);

    var harness = harness(messages);
    when(harness.knowledgeDao.findKnowledge(anyString(), anyInt(), eq(DOMAIN)))
        .thenAnswer(call -> {
          gate.requireRetrievable(DOMAIN);
          return List.of();
        });
    when(harness.metrics.recall(anyString(), eq(DOMAIN), anyDouble(), anyInt()))
        .thenAnswer(call -> {
          gate.requireRetrievable(DOMAIN);
          return List.of();
        });

    for (var endpoint : List.of(
        Map.entry(KNOWLEDGE_SEARCH, "{\"query\":\"return policy\",\"limit\":5}"),
        Map.entry(METRICS_RECALL, "{\"question\":\"monthly revenue\"}"))) {
      var body = harness.mvc.perform(post(endpoint.getKey())
              .header("Accept-Language", "zh-CN")
              .contentType(MediaType.APPLICATION_JSON)
              .content(endpoint.getValue()))
          .andExpect(status().isConflict())
          .andExpect(jsonPath("$.error.code").value("VECTOR_NOT_READY"))
          .andExpect(jsonPath("$.error.message").value(zhMessage))
          .andReturn().getResponse().getContentAsString();
      var parsed = JSON.parseObject(body);
      assertEquals(Set.of("error"), parsed.keySet());
      assertEquals(Set.of("code", "message"), parsed.getJSONObject("error").keySet());
    }
  }

  @Test
  void unexpectedExceptionsStillReturn500OntologyQueryFailed() throws Exception {
    var harness = harness((language, key) -> key);
    when(harness.knowledgeDao.findKnowledge(anyString(), anyInt(), eq(DOMAIN)))
        .thenThrow(new IllegalStateException("database connection lost"));
    when(harness.metrics.recall(anyString(), eq(DOMAIN), anyDouble(), anyInt()))
        .thenThrow(new RuntimeException("unexpected recall failure"));

    var knowledgeBody = harness.mvc.perform(post(KNOWLEDGE_SEARCH)
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"query\":\"return policy\",\"limit\":5}"))
        .andExpect(status().isInternalServerError())
        .andExpect(jsonPath("$.error.code").value("ONTOLOGY_QUERY_FAILED"))
        .andExpect(jsonPath("$.error.message").value("database connection lost"))
        .andReturn().getResponse().getContentAsString();
    assertEquals(Set.of("error"), JSON.parseObject(knowledgeBody).keySet());

    var recallBody = harness.mvc.perform(post(METRICS_RECALL)
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"question\":\"monthly revenue\"}"))
        .andExpect(status().isInternalServerError())
        .andExpect(jsonPath("$.error.code").value("ONTOLOGY_QUERY_FAILED"))
        .andExpect(jsonPath("$.error.message").value("unexpected recall failure"))
        .andReturn().getResponse().getContentAsString();
    assertEquals(Set.of("error"), JSON.parseObject(recallBody).keySet());
  }

  @Test
  void fieldRefusalDoesNotDiscloseTheFieldOrOtherSchema() throws Exception {
    var harness = harness((language, key) -> key);
    var fields = new FieldPermission("orders");
    fields.setVisibleFields(Set.of("id"));
    var permission = new UserDataPermission();
    permission.setFieldPermissions(List.of(fields));
    var user = new QueryAccessService.GrantUser("reader", DOMAIN);
    when(harness.authorization.access(any())).thenReturn(new QueryAccessService.Access(user, permission, null, null, null));
    when(harness.admin.getJSONRule(DOMAIN)).thenReturn(JSON.parseObject("""
        {"classDef":[{"className":"orders","attrs":[{"name":"id","type":"varchar"},{"name":"margin","type":"text"}]},
                     {"className":"hidden_class","attrs":[]}]}
        """));

    var response = harness.mvc.perform(post("/ontology/query/distinct-values")
            .contentType(MediaType.APPLICATION_JSON).content("{\"className\":\"orders\",\"attribute\":\"margin\"}"))
        .andExpect(status().isForbidden())
        .andExpect(jsonPath("$.code").value("FIELD_FORBIDDEN"))
        .andExpect(jsonPath("$.message").isNotEmpty())
        .andReturn().getResponse();
    assertEquals(Set.of("code", "message"), JSON.parseObject(response.getContentAsString()).keySet());
    assertFalse(response.getContentAsString().contains("margin"));
    assertFalse(response.getContentAsString().contains("hidden_class"));
  }

  @Test
  void explicitAgentHttpExceptionPreservesStatusAndCode() throws Exception {
    var harness = harness((language, key) -> key);
    when(harness.knowledgeDao.findKnowledge(anyString(), anyInt(), eq(DOMAIN)))
        .thenThrow(new AgentHttpException(503, "DEPENDENCY_UNAVAILABLE", "Agent runtime is unavailable"));

    harness.mvc.perform(post(KNOWLEDGE_SEARCH)
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"query\":\"return policy\",\"limit\":5}"))
        .andExpect(status().isServiceUnavailable())
        .andExpect(jsonPath("$.error.code").value("DEPENDENCY_UNAVAILABLE"))
        .andExpect(jsonPath("$.error.message").value("Agent runtime is unavailable"));
  }

  private Harness harness(LangService messages) {
    var authorization = mock(QueryAccessService.class);
    var user = new QueryAccessService.GrantUser("reader", DOMAIN);
    var permission = new UserDataPermission();
    permission.setFullData(true);
    when(authorization.access(any()))
        .thenReturn(new QueryAccessService.Access(user, permission, null, null, null));

    var admin = mock(AdminService.class);
    when(admin.getJSONRule(DOMAIN)).thenReturn(Map.of("classDef", List.of()));
    var metrics = mock(MetricViewService.class);
    var knowledgeDao = mock(KnowledgeDao.class);
    var ontology = new OntologyQueryService(admin, mock(DslService.class), metrics, knowledgeDao);
    ReflectionTestUtils.setField(ontology, "metricDefinitions", mock(CapabilityDefinitions.class));

    var controller = new OntologyQueryController(
        authorization, ontology, mock(QueryOutputService.class), mock(QueryJobService.class));
    var mvc = MockMvcBuilders.standaloneSetup(controller)
        .setControllerAdvice(new OntologyQueryErrors(messages), new BaseControllerAdvice())
        .setMessageConverters(new MappingJackson2HttpMessageConverter())
        .build();
    return new Harness(mvc, metrics, knowledgeDao, authorization, admin);
  }

  private record Harness(MockMvc mvc, MetricViewService metrics, KnowledgeDao knowledgeDao,
                         QueryAccessService authorization, AdminService admin) {}
}
