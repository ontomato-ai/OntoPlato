package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class OntologyAgentModelSettingsTest {
  private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
  private final AgentRuntimeClient runtime = mock(AgentRuntimeClient.class);
  private final OntologyAgentModelSettings models = new OntologyAgentModelSettings(jdbc, runtime);
  private final String explainId = OntologyGenerationService.agentId("explain");

  @Test void catalogCoversBackgroundTasksOnlyAndRejectsRetiredAndUnknownIds() {
    var catalog = models.catalog();
    assertEquals(List.of("describe", "explain", "metric", "quality"),
        catalog.stream().map(OntologyAgentModelSettings.Agent::kind).toList());
    assertEquals(catalog.size(), catalog.stream().map(OntologyAgentModelSettings.Agent::id).distinct().count(),
        "every catalog id is unique");
    String actionId = OntologyGenerationService.agentId("action");
    assertEquals(404, assertThrows(AgentHttpException.class, () -> models.read("d", actionId)).status());
    assertEquals(404, assertThrows(AgentHttpException.class, () -> models.save("d", actionId, new JSONObject())).status());
    assertThrows(AgentHttpException.class, () -> models.save("d", OntologyAgentStore.RETRIEVER, new JSONObject()));
    assertThrows(AgentHttpException.class, () -> models.save("d", "unknown", new JSONObject()));
    verifyNoInteractions(runtime, jdbc);
  }

  @Test void aMissingModelIsRejectedBeforeWriting() throws Exception {
    when(runtime.checkChatModelSelection("d", "legacy/missing", null))
        .thenReturn(new AgentRuntimeClient.ChatModelSelectionCheck(false, true));
    var failure = assertThrows(AgentHttpException.class, () -> models.save("d", explainId,
        JSONObject.of("modelSelection", JSONObject.of("modelId", "legacy/missing"))));
    assertEquals(400, failure.status());
    verifyNoInteractions(jdbc);
  }

  @Test void aLevelOfItsOwnWhileFollowingTheDomainDefaultIsRejectedBeforeWriting() throws Exception {
    when(runtime.checkChatModelSelection("d", null, "default"))
        .thenReturn(new AgentRuntimeClient.ChatModelSelectionCheck(true, false));
    var failure = assertThrows(AgentHttpException.class, () -> models.save("d", explainId,
        JSONObject.of("modelSelection", JSONObject.of("modelId", null, "reasoningLevel", "default"))));
    assertEquals(400, failure.status());
    assertTrue(failure.getMessage().startsWith("Following the domain default"), failure.getMessage());
    verifyNoInteractions(jdbc);
  }

  @Test void defaultNeedsNoModelReadAndStoredMissingIdsStayVisible() throws Exception {
    when(jdbc.queryForList(anyString(), eq("d"), eq(explainId)))
        .thenReturn(List.of(java.util.Map.of("model_selection", "{\"modelId\":\"legacy/deleted\"}")));
    assertEquals("legacy/deleted", models.selection("d", explainId).getString("modelId"));
    models.save("d", explainId, JSONObject.of("modelSelection", new JSONObject()));
    var saved = org.mockito.ArgumentCaptor.forClass(String.class);
    verify(jdbc).update(anyString(), eq("d"), eq(explainId), saved.capture());
    assertTrue(JSONObject.parseObject(saved.getValue()).containsKey("modelId"), saved.getValue());
    assertNull(JSONObject.parseObject(saved.getValue()).getString("modelId"), saved.getValue());
    verifyNoInteractions(runtime);
  }

  @Test void definitionsUseTheirOwnSelectionInTheSameDomain() throws Exception {
    var selections = mock(OntologyAgentModelSettings.class);
    when(selections.selection(eq("d"), anyString()))
        .thenAnswer(call -> JSONObject.of("modelId", call.getArgument(1), "reasoningLevel", "low"));
    var definitions = new OntologyAgentDefinitions(
        runtime,
        mock(io.ontomato.dataengine.service.RuntimeCodeClient.class),
        selections,
        new PlatformSkillLibrary(),
        mock(io.ontomato.dataengine.productstorage.GovernedProductStorageService.class),
        new io.ontomato.dataengine.productstorage.PresetAgentCatalog(new com.fasterxml.jackson.databind.ObjectMapper())) {
      @Override public String resource(String path) { return path.endsWith(".json") ? "\"contract\"" : "prompt"; }
    };
    assertSelection("retriever-stored", definitions.definition("d", "en", 1000, List.of(),
        JSONObject.of("modelSelection", JSONObject.of("modelId", "retriever-stored", "reasoningLevel", "low"))));
    assertSelection(OntologyAgentDefinitions.METRICVIEW_AGENT, definitions.metricView("d", "prompt", "en", 1000, List.of()));
    for (String kind : OntologyGenerationService.KINDS) {
      var generated = definitions.generation("d", kind, "prompt", "en", 1000, List.of());
      if (OntologyAgentModelSettings.TASK_KINDS.contains(kind)) {
        assertSelection(OntologyGenerationService.agentId(kind), generated);
      } else {
        assertTrue(generated.containsKey("modelId"));
        assertNull(generated.getString("modelId"));
        assertNull(generated.getString("reasoningLevel"));
      }
    }
    verify(selections, never()).selection("d", OntologyGenerationService.agentId("action"));
  }

  private static void assertSelection(String modelId, JSONObject definition) {
    assertEquals(modelId, definition.getString("modelId"));
    assertEquals("low", definition.getString("reasoningLevel"));
  }

  @Test void systemModelManagementListIncludesOnlyBackgroundTasks() {
    var jdbc = mock(JdbcTemplate.class);
    var models = new OntologyAgentModelSettings(jdbc, mock(AgentRuntimeClient.class));
    var list = models.list("d").getJSONArray("agents");
    assertEquals(List.of("describe", "explain", "metric", "quality"),
        list.stream().map(JSONObject::from).map(model -> model.getString("kind")).toList());
    assertTrue(list.stream().map(JSONObject::from).anyMatch(model -> explainId.equals(model.getString("id"))));
    assertTrue(list.stream().map(JSONObject::from).noneMatch(model -> OntologyAgentStore.RETRIEVER.equals(model.getString("id"))));
    verify(jdbc, never()).queryForList(anyString(), eq("d"), eq(OntologyAgentStore.RETRIEVER));
    verify(jdbc, never()).queryForList(anyString(), eq("d"), eq(OntologyGenerationService.agentId("action")));
  }
}
