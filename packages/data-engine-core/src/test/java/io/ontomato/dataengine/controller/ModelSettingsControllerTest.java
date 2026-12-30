package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.impl.LangServiceImpl;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.sys.bean.UserDetail;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.episteme.EpistemeReadService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.agent.*;
import io.ontomato.dataengine.service.identity.AgentExecutionSettings;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.dao.VectorRebuildStateDao;
import io.ontomato.dataengine.service.ai.EmbeddingSelection;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.service.vector.VectorRebuildOperations;
import io.ontomato.dataengine.service.vector.VectorRebuildService;
import io.ontomato.dataengine.service.vector.VectorRebuildStatus;
import io.ontomato.dataengine.service.vector.VectorRebuildTracker;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

class ModelSettingsControllerTest {
  private final AgentRuntimeClient runtime = mock(AgentRuntimeClient.class);
  private final OntologyAgentAccess access = mock(OntologyAgentAccess.class);
  private final OntologyAgentModelSettings agents = mock(OntologyAgentModelSettings.class);
  private final ManagementRequestAccess management = mock(ManagementRequestAccess.class);
  private final AuthorizationService authorization = mock(AuthorizationService.class);
  private final RetrieverAccess retrieverAccess = new RetrieverAccess(authorization);
  private final VerifiedIdentity viewer = new VerifiedIdentity("verified-domain", "user", CredentialLimit.UNRESTRICTED);
  private final SubjectContext subject = new SubjectContext(viewer, null, null, null, null);

  private void permit(Verb verb, boolean allowed) {
    when(authorization.resolveSubject(viewer)).thenReturn(subject);
    when(authorization.decide(subject, new ObjectAccess(
        new ObjectTarget("verified-domain", Kind.AGENT, OntologyAgentStore.RETRIEVER), verb,
        new OwnerFacts(null, DefinitionState.PUBLISHED))))
        .thenReturn(new Decision(allowed, "OBJECT_FORBIDDEN", "Agent permission is required"));
  }
  private final ModelSettingsController controller = new ModelSettingsController(runtime, access, agents, management);
  private final OntologyAgentDefinitions definitions = mock(OntologyAgentDefinitions.class);

  private void identity() {
    var user = new UserDetail();
    user.setId("user");
    user.setDomainId("verified-domain");
    when(management.require(anyString())).thenReturn(user);
    when(access.authenticated(any())).thenReturn(new OntologyAgentAccess.Context(
        new OntologyAgentStore.Owner("user", "verified-domain"), null, null, null, "en", null, null));
  }

  private static List<JSONObject> options(JSONObject field) {
    assertEquals("cascade", field.getJSONObject("control").getString("presentation"));
    return field.getJSONObject("control").getJSONArray("options").toJavaList(JSONObject.class);
  }

  private static JSONObject field(JSONObject form, String path) {
    return form.getJSONArray("fields").toJavaList(JSONObject.class).stream()
        .filter(candidate -> path.equals(candidate.getString("path"))).findFirst().orElseThrow();
  }

  @Test void modelUsageFormOffersEachModelWithItsLevelsAndKeepsAnUnavailableLevelSelected() throws Exception {
    when(runtime.json("verified-domain", "model-settings", "/v1/models/settings", "GET", null, null))
        .thenReturn(JSONObject.parseObject("""
            {"models":{"chat":{"connection":"one","model":"chat","type":"chat"},
              "next":{"connection":"two","model":"next","type":"chat"},
              "plain":{"connection":"two","model":"plain","type":"chat"}},"defaultModel":"chat",
              "descriptions":{"chat":{"levels":["high"]},"next":{"levels":["low"]},"plain":{"levels":[]}}}
            """));
    when(agents.list("verified-domain")).thenReturn(JSONObject.parseObject("""
        {"agents":[{"id":"%s","kind":"quality","modelSelection":{"modelId":"chat"}}]}
        """.formatted(OntologyGenerationService.agentId("quality"))));
    var panel = new ModelUsagePanelReads((language, key) -> key, new ChatModelChoices((language, key) -> key));
    var stored = (JSONObject) controller.modelUsagePanelForm(panel).handler().read(subject, Map.of("primaryKey", "domain"));
    assertEquals(JSONObject.of("modelId", "chat"), stored.getJSONObject("values").getJSONObject("taskSelections").get("quality"));
    var values = options(field(stored, "/defaultSelection")).stream().map(option -> option.get("value")).toList();
    assertEquals(List.of(JSONObject.of("modelId", null), JSONObject.of("modelId", "chat"),
        JSONObject.of("modelId", "chat", "reasoningLevel", "high"), JSONObject.of("modelId", "next"),
        JSONObject.of("modelId", "next", "reasoningLevel", "low"), JSONObject.of("modelId", "plain")), values);
    assertFalse(stored.toJSONString().contains("$ref"));

    var draft = Map.of("defaultSelection", Map.of("modelId", "next", "reasoningLevel", "high"),
        "taskSelections", Map.of("quality", Map.of("modelId", "chat", "reasoningLevel", "default")));
    var form = (JSONObject) controller.modelUsagePanelForm(panel).handler().read(subject,
        Map.of("primaryKey", "domain", "values", draft));
    var chat = field(form, "/defaultSelection");
    assertEquals("panels.modelSettings.usage.reasoningUnavailable", chat.getString("warning"));
    var held = options(chat).stream().filter(option -> option.getBooleanValue("disabled")).toList();
    assertEquals(1, held.size());
    assertEquals(JSONObject.of("modelId", "next", "reasoningLevel", "high"), held.getFirst().get("value"));
    assertEquals(List.of("next"), held.getFirst().getJSONArray("groupPath"));
    // The held "default" of a named model is the same choice as leaving the level out, so it is offered as held.
    var task = field(form, "/taskSelections/quality");
    assertNull(task.getString("warning"));
    assertTrue(options(task).stream().anyMatch(option ->
        JSONObject.of("modelId", "chat", "reasoningLevel", "default").equals(option.get("value"))));
    // Following the domain default is one choice of the first column, with no levels of its own.
    var follow = options(task).stream().filter(option -> option.getJSONObject("value").get("modelId") == null).toList();
    assertEquals(1, follow.size());
    assertEquals(JSONObject.of("modelId", null), follow.getFirst().get("value"));
    assertNull(follow.getFirst().get("groupPath"));
    assertEquals("panels.modelSettings.usage.followDefaultCurrent", follow.getFirst().getString("label"));

    var invalid = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
        () -> controller.modelUsagePanelForm(panel).handler().read(subject,
            Map.of("primaryKey", "domain", "values", Map.of("defaultSelection", Map.of("modelId", "chat"),
                "taskSelections", Map.of("quality", false)))));
    assertEquals("PANEL_READ_OWNER_RESPONSE_INVALID", invalid.code());
  }

  @Test void chatModelChoicesKeepARemovedModelSelectedAsUnavailable() {
    var choices = new ChatModelChoices((language, key) -> key);
    var library = new ChatModelChoices.Library(List.of(new ChatModelChoices.Model("chat", List.of())), "chat", null);
    var offered = choices.choices(library, true, JSONObject.of("modelId", "gone", "reasoningLevel", "low"), "en");
    assertEquals("panels.modelSettings.usage.missingWarning", offered.warning());
    var last = offered.options().getLast();
    assertTrue(last.getBooleanValue("disabled"));
    assertEquals(JSONObject.of("modelId", "gone", "reasoningLevel", "low"), last.get("value"));
    assertNull(last.get("groupPath"));
    // A level held while following the domain default stays selected, unavailable, with why.
    var follow = choices.choices(library, true, JSONObject.of("modelId", null, "reasoningLevel", "default"), "en");
    assertEquals("panels.modelSettings.usage.followLevelUnavailable", follow.warning());
    assertEquals(JSONObject.of("modelId", null), follow.options().getFirst().get("value"));
    var held = follow.options().getLast();
    assertTrue(held.getBooleanValue("disabled"));
    assertEquals("panels.modelSettings.usage.followLevelUnavailable", held.getString("disabledReason"));
    assertEquals(JSONObject.of("modelId", null, "reasoningLevel", "default"), held.get("value"));
  }

  @Test void modelLibraryReadsReturnRecordsFromRuntimeFacts() throws Exception {
    when(runtime.json("verified-domain", "model-settings", "/v1/models/settings", "GET", null, null))
        .thenReturn(JSONObject.parseObject("""
            {
              "connections":{"api":{"provider":"openai","apiKey":"******1234"}},
              "models":{"chat":{"connection":"api","model":"upstream","type":"chat"}},
              "descriptions":{},"defaultModel":"chat","embeddingModel":null,
              "providers":{"openai":{"requiresApiBase":true,"supportsEmbeddings":false}},
              "defaultContextWindow":3072
            }
            """));
    var panel = new ModelLibraryPanelReads((language, key) -> key);
    var target = Map.<String, Object>of("primaryKey", "api");
    var record = (Map<?, ?>) controller.modelConnectionPanelRecord(panel).handler().read(subject, target);
    assertEquals(false, ((Map<?, ?>) record.get("outputs")).get("supportsEmbeddings"));
    assertEquals("incomplete", ((Map<?, ?>) record.get("fields")).get("status"));
    assertEquals(List.of(record), controller.modelConnectionPanelList(panel).handler().read(subject, Map.of()));
    var model = controller.modelEntryPanelRecord(panel).handler().read(subject, Map.of("primaryKey", "chat"));
    assertTrue(model.toString().contains("text=3K"));
    assertEquals("chat", ((Map<?, ?>) ((List<?>) controller.modelConnectionPanelModels(panel)
        .handler().read(subject, target)).getFirst()).get("primaryKey"));
    verify(management, times(4)).require(subject, "settings.models.read");
    assertFalse(record.toString().contains("******1234"));
  }

  private final ChatModelChoices choices = new ChatModelChoices((language, key) -> key);

  private void modelOptions() throws Exception {
    when(runtime.json("verified-domain", "model-options", "/v1/models/options", "GET", null, null))
        .thenReturn(JSONObject.parseObject("""
            {"models":[{"name":"embed","type":"embedding","dimensions":2},{"name":"owner-model","type":"chat","levels":["default","low"]}],
              "defaultModel":"owner-model","defaultReasoningLevel":"default","embeddingModel":null}
            """));
  }

  private static List<Object> choiceValues(JSONObject facts) {
    return facts.getJSONObject("modelChoices").getJSONArray("options").stream().map(option -> ((JSONObject) option).get("value")).toList();
  }

  @Test void agentDefinitionFormsUseTheCurrentCreateViewEditAndExecutionIdentityFacts() throws Exception {
    modelOptions();
    var roles = new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true);
    var admin = new SubjectContext(viewer, roles, Map.of(), Set.of(), Set.of());
    var createGate = io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.AGENT);
    var policies = mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class);
    var knowledgeReads = mock(EpistemeReadService.class);
    var spaceOption = JSONObject.of("value", "space-1", "label", "Product docs", "disabled", false);
    spaceOption.put("description", null);
    spaceOption.put("disabledReason", null);
    when(knowledgeReads.readableSpaceOptions("verified-domain", "user")).thenReturn(List.of(spaceOption));
    var create = controller.agentDefinitionPanelCreateForm(authorization, policies, mock(AgentExecutionSettings.class), choices, knowledgeReads);
    when(authorization.decide(admin, createGate)).thenReturn(new Decision(true, null, null))
        .thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "Creation revoked"));
    var initial = Map.<String, Object>of("modelSelection", JSONObject.of("modelId", null));
    var created = (JSONObject) create.handler().read(admin, initial);
    assertTrue(created.getBooleanValue("canSetExecutionUser"));
    assertEquals(List.of(spaceOption), created.get("knowledgeSpaceOptions"));
    assertEquals(List.of(JSONObject.of("modelId", null), JSONObject.of("modelId", "owner-model"),
        JSONObject.of("modelId", "owner-model", "reasoningLevel", "low")), choiceValues(created));
    assertEquals("Creation revoked",
        assertThrows(AgentHttpException.class, () -> create.handler().read(admin, initial)).getMessage());

    var form = controller.agentDefinitionPanelForm(authorization, mock(AgentExecutionSettings.class), choices, definitions, knowledgeReads);
    var target = new ObjectTarget("verified-domain", Kind.AGENT, "local");
    var owner = new OwnerFacts("author", DefinitionState.PUBLISHED);
    var params = Map.<String, Object>of("primaryKey", "local", "ownerId", "author",
        "modelSelection", JSONObject.of("modelId", "gone"));
    when(authorization.decide(admin, new ObjectAccess(target, Verb.VIEW, owner)))
        .thenReturn(new Decision(true, null, null), new Decision(false, "OBJECT_FORBIDDEN", "View revoked"));
    when(authorization.decide(admin, new ObjectAccess(target, Verb.EDIT, owner))).thenReturn(new Decision(false, null, null));
    var facts = (JSONObject) form.handler().read(admin, params);
    assertFalse(facts.getBooleanValue("editable"));
    assertEquals(List.of(spaceOption), facts.get("knowledgeSpaceOptions"));
    assertEquals("panels.modelSettings.usage.missingWarning", facts.getJSONObject("modelChoices").getString("warning"));
    assertEquals(JSONObject.of("modelId", "gone"), choiceValues(facts).getLast());
    assertEquals("View revoked",
        assertThrows(AgentHttpException.class, () -> form.handler().read(admin, params)).getMessage());
    verifyNoInteractions(agents);
  }

  @Test void agentDefinitionCreateFormPreservesNullModelIdAcrossJacksonAndHandlesUnsetDomainDefault() throws Exception {
    var roles = new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true);
    var admin = new SubjectContext(viewer, roles, Map.of(), Set.of(), Set.of());
    var policies = mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class);
    var knowledgeReads = mock(EpistemeReadService.class);
    when(knowledgeReads.readableSpaceOptions("verified-domain", "user")).thenReturn(List.of());
    when(authorization.decide(admin, io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.AGENT)))
        .thenReturn(new Decision(true, null, null));

    var create = controller.agentDefinitionPanelCreateForm(authorization, policies, mock(AgentExecutionSettings.class), choices, knowledgeReads);
    var modelChoicesRead = controller.agentDefinitionModelChoices(choices);
    var usagePanel = new ModelUsagePanelReads((language, key) -> key, choices);
    var usageSettings = JSONObject.parseObject("""
        {"connections":{"one":{"provider":"openai"}},"models":{"chat":{"connection":"one","model":"chat","type":"chat"}},
          "defaultModel":null,"descriptions":{"chat":{"levels":[]}}}
        """);
    var usageAgents = JSONObject.parseObject("""
        {"agents":[{"id":"%s","kind":"quality","modelSelection":{"modelId":"chat"}}]}
        """.formatted(OntologyGenerationService.agentId("quality")));
    @org.springframework.web.bind.annotation.RestController
    class PanelReadBoundary {
      @org.springframework.web.bind.annotation.PostMapping("/test-panel/create-form")
      Object createForm(@org.springframework.web.bind.annotation.RequestBody Map<String, Object> parameters) throws Exception {
        return create.handler().read(admin, parameters);
      }

      @org.springframework.web.bind.annotation.PostMapping("/test-panel/model-choices")
      Object modelChoices(@org.springframework.web.bind.annotation.RequestBody Map<String, Object> parameters) throws Exception {
        return modelChoicesRead.handler().read(admin, parameters);
      }

      @org.springframework.web.bind.annotation.PostMapping("/test-panel/usage-form")
      Object usageForm(@org.springframework.web.bind.annotation.RequestBody Map<String, Object> draft) {
        return usagePanel.form(usageSettings, usageAgents, draft, "en");
      }
    }
    var http = MockMvcBuilders.standaloneSetup(new PanelReadBoundary()).build();

    modelOptions();
    http.perform(post("/test-panel/create-form")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"modelSelection\":{\"modelId\":null}}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.modelChoices.options[0].value", org.hamcrest.Matchers.hasKey("modelId")))
        .andExpect(jsonPath("$.modelChoices.options[0].value.modelId").value(org.hamcrest.Matchers.nullValue()))
        .andExpect(jsonPath("$.modelChoices.options[0].label").value("panels.modelSettings.usage.followDefaultCurrent"))
        .andExpect(jsonPath("$.modelChoices.options[0].disabled").value(false))
        .andExpect(jsonPath("$.modelChoices.warning").doesNotExist());

    // Contract allows an omitted modelId in an unparsed draft object.
    http.perform(post("/test-panel/model-choices")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"modelSelection\":{}}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.options[0].label").value("panels.modelSettings.usage.followDefaultCurrent"))
        .andExpect(jsonPath("$.options[0].disabled").value(false))
        .andExpect(jsonPath("$.warning").doesNotExist());

    when(runtime.json("verified-domain", "model-options", "/v1/models/options", "GET", null, null))
        .thenReturn(JSONObject.parseObject("""
            {"models":[{"name":"owner-model","type":"chat","levels":["default","low"]}],
              "defaultModel":null,"defaultReasoningLevel":"default","embeddingModel":null}
            """));
    http.perform(post("/test-panel/create-form")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"modelSelection\":{\"modelId\":null}}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.modelChoices.options[0].value", org.hamcrest.Matchers.hasKey("modelId")))
        .andExpect(jsonPath("$.modelChoices.options[0].value.modelId").value(org.hamcrest.Matchers.nullValue()))
        .andExpect(jsonPath("$.modelChoices.options[0].label").value("panels.modelSettings.usage.followDefaultUnset"))
        .andExpect(jsonPath("$.modelChoices.options[0].disabled").value(false))
        .andExpect(jsonPath("$.modelChoices.warning").value("panels.modelSettings.usage.followDefaultUnsetHint"));

    // Explicit reasoningLevel while following an unset domain default keeps followLevelUnavailable warning priority.
    http.perform(post("/test-panel/model-choices")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"modelSelection\":{\"modelId\":null,\"reasoningLevel\":\"low\"}}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.warning").value("panels.modelSettings.usage.followLevelUnavailable"))
        .andExpect(jsonPath("$.options[?(@.disabled == true)].value.modelId", org.hamcrest.Matchers.contains(org.hamcrest.Matchers.nullValue())))
        .andExpect(jsonPath("$.options[?(@.disabled == true)].disabledReason", org.hamcrest.Matchers.contains("panels.modelSettings.usage.followLevelUnavailable")));

    // Explicit configured model in a domain without a default clears the unset-default warning.
    http.perform(post("/test-panel/model-choices")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"modelSelection\":{\"modelId\":\"owner-model\"}}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.warning").doesNotExist());

    // Removed explicit model stays listed as disabled with missingWarning.
    http.perform(post("/test-panel/model-choices")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"modelSelection\":{\"modelId\":\"gone\"}}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.warning").value("panels.modelSettings.usage.missingWarning"))
        .andExpect(jsonPath("$.options[?(@.disabled == true)].value.modelId", org.hamcrest.Matchers.contains("gone")))
        .andExpect(jsonPath("$.options[?(@.disabled == true)].disabledReason", org.hamcrest.Matchers.contains("panels.modelSettings.usage.unavailableReason")));

    // Model usage draft preserves null modelId through Jackson and avoids repeating the agent-form hint.
    http.perform(post("/test-panel/usage-form")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"defaultSelection\":{\"modelId\":null},\"taskSelections\":{\"quality\":{\"modelId\":null}}}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.values.taskSelections.quality", org.hamcrest.Matchers.hasKey("modelId")))
        .andExpect(jsonPath("$.values.taskSelections.quality.modelId").value(org.hamcrest.Matchers.nullValue()))
        .andExpect(jsonPath("$.fields[?(@.path == '/taskSelections/quality')].control.options[0].value",
            org.hamcrest.Matchers.everyItem(org.hamcrest.Matchers.hasKey("modelId"))))
        .andExpect(jsonPath("$.fields[?(@.path == '/taskSelections/quality')].control.options[0].value.modelId",
            org.hamcrest.Matchers.contains(org.hamcrest.Matchers.nullValue())))
        .andExpect(jsonPath("$.fields[?(@.path == '/taskSelections/quality')].control.options[0].label",
            org.hamcrest.Matchers.contains("panels.modelSettings.usage.followDefaultUnset")))
        .andExpect(jsonPath("$.fields[?(@.path == '/taskSelections/quality')].warning").isEmpty());

    for (String locale : List.of("en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar")) {
      var entries = JSON.parseArray(Files.readString(Path.of("conf-defaults/lang/" + locale + ".json")));
      var byKey = new java.util.HashMap<String, String>();
      for (int i = 0; i < entries.size(); i++) {
        var entry = entries.getJSONObject(i);
        byKey.put(entry.getString("key"), entry.getString("value"));
      }
      for (String key : List.of("panels.modelSettings.usage.followDefaultUnset", "panels.modelSettings.usage.followDefaultUnsetHint")) {
        assertTrue(byKey.containsKey(key), locale + " missing " + key);
        assertFalse(byKey.get(key).isBlank(), locale + " blank " + key);
      }
    }
  }

  @Test void agentDefinitionFormReadsRetrieverPromptThroughUnifiedFormFacts() throws Exception {
    modelOptions();
    var roles = new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false);
    var reader = new SubjectContext(viewer, roles, Map.of(), Set.of(), Set.of());
    var target = new ObjectTarget("verified-domain", Kind.AGENT, OntologyAgentStore.RETRIEVER);
    var owner = new OwnerFacts(null, DefinitionState.PUBLISHED);
    when(authorization.decide(reader, new ObjectAccess(target, Verb.VIEW, owner)))
        .thenReturn(new Decision(true, null, null), new Decision(true, null, null),
            new Decision(false, "OBJECT_FORBIDDEN", "View required"));
    when(authorization.decide(reader, new ObjectAccess(target, Verb.EDIT, owner)))
        .thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "Edit required"));
    var knowledgeReads = mock(EpistemeReadService.class);
    when(knowledgeReads.readableSpaceOptions("verified-domain", "user")).thenReturn(List.of());
    var form = controller.agentDefinitionPanelForm(authorization, mock(AgentExecutionSettings.class), choices, definitions, knowledgeReads);
    when(definitions.retrieverSystemPrompt(anyString())).thenReturn("Retrieve");
    var params = new java.util.HashMap<String, Object>();
    params.put("primaryKey", OntologyAgentStore.RETRIEVER);
    params.put("ownerId", null);
    params.put("modelSelection", JSONObject.of("modelId", "owner-model"));

    var facts = (JSONObject) form.handler().read(reader, params);
    assertEquals("Retrieve", facts.getString("systemPrompt"));
    assertFalse(facts.getBooleanValue("editable"));
    assertNull(facts.getJSONObject("modelChoices").get("warning"));

    var draftParams = new java.util.HashMap<>(params);
    draftParams.put("modelSelection", Map.of("modelId", "owner-model", "reasoningLevel", "max"));
    var draft = (JSONObject) form.handler().read(reader, draftParams);
    assertEquals("panels.modelSettings.usage.reasoningUnavailable", draft.getJSONObject("modelChoices").getString("warning"));

    assertThrows(AgentHttpException.class, () -> form.handler().read(reader, params));
    assertEquals("Retrieve", controller.agentDefinitionRetrieverPrompt(definitions).handler().read(reader, Map.of()));
    verifyNoInteractions(agents);
  }

  @Test void agentFormValidationUsesTheSameIdentityAndModelOwnersInOrder() throws Exception {
    modelOptions();
    var roles = new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true);
    var admin = new SubjectContext(viewer, roles, Map.of(), Set.of(), Set.of());
    var executions = mock(AgentExecutionIdentity.class);
    var settings = new AgentExecutionSettings(executions, null, null);
    when(authorization.decide(admin, io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.AGENT))).thenReturn(new Decision(true, null, null));
    when(executions.requireTarget("verified-domain", "invalid"))
        .thenThrow(new AgentHttpException(403, "EXECUTION_USER_INVALID", "Member no longer active"));
    var read = controller.agentDefinitionPanelCreateForm(authorization,
        mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class), settings, choices, mock(EpistemeReadService.class));
    var selection = JSONObject.of("modelId", "owner-model", "reasoningLevel", "low");
    Map<String, Object> invalid = Map.of("modelSelection", selection, "validation",
        JSONObject.of("oldExecutionUserId", null, "executionUserId", "invalid", "modelSelection", selection));
    assertEquals("Member no longer active", ((JSONObject) read.handler().read(admin, invalid)).getString("executionError"));
    verify(runtime, never()).checkChatModelSelection(anyString(), any(), any());

    when(runtime.checkChatModelSelection("verified-domain", "owner-model", "low")).thenCallRealMethod();
    when(runtime.checkChatModelSelections("verified-domain",
        List.of(new AgentRuntimeClient.ChatModelSelection("owner-model", "low")))).thenCallRealMethod();
    var modelCheckRequest = Map.of("selections", List.of(JSONObject.of("modelId", "owner-model", "reasoningLevel", "low")));
    when(runtime.json("verified-domain", "agent-model-selection", "/v1/models/chat-selection/check", "POST", modelCheckRequest, null))
        .thenReturn(JSONObject.of("results", List.of(JSONObject.of("modelAllowed", true, "reasoningAllowed", false))));
    Map<String, Object> valid = Map.of("modelSelection", selection, "validation",
        JSONObject.of("oldExecutionUserId", null, "executionUserId", "member", "modelSelection", selection));
    var facts = (JSONObject) read.handler().read(admin, valid);
    assertTrue(facts.getBooleanValue("modelAllowed"));
    assertFalse(facts.getBooleanValue("reasoningAllowed"));
    verify(executions).requireTarget("verified-domain", "member");
    verify(runtime).json("verified-domain", "agent-model-selection", "/v1/models/chat-selection/check", "POST", modelCheckRequest, null);
  }

  @Test void describesTheUnmodifiedDraftInTheVerifiedDomainAfterPermission() throws Exception {
    var converter = new org.springframework.http.converter.json.MappingJackson2HttpMessageConverter();
    var input = new org.springframework.mock.http.MockHttpInputMessage(
        """
        {"domainId":"other","model":{"additionalRequestParameters":{"thinking":{"budget":null},"stop":[false,null]}}}
        """.getBytes(java.nio.charset.StandardCharsets.UTF_8));
    input.getHeaders().setContentType(MediaType.APPLICATION_JSON);
    @SuppressWarnings("unchecked")
    var draft = (Map<String, Object>) converter.read(Map.class, input);
    assertInstanceOf(Map.class, draft.get("model"));
    var model = (Map<?, ?>) draft.get("model");
    var patch = (Map<?, ?>) model.get("additionalRequestParameters");
    assertInstanceOf(List.class, patch.get("stop"));
    var result = JSONObject.of("preview", List.of(Map.of("after", Map.of("thinking", false))));
    when(runtime.json("verified-domain", "model-describe", "/v1/models/describe", "POST", draft, null))
        .thenReturn(result);
    var handler = controller.modelSettingsDescribe().handler();
    assertEquals(result, handler.read(subject, draft));
    var order = inOrder(management, runtime);
    order.verify(management).require(subject, "settings.models.test");
    order.verify(runtime).json(eq("verified-domain"), eq("model-describe"), eq("/v1/models/describe"),
        eq("POST"), same(draft), isNull());

    clearInvocations(runtime);
    doThrow(new ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN))
        .when(management).require(subject, "settings.models.test");
    assertThrows(ResponseStatusException.class, () -> handler.read(subject, draft));
    verifyNoInteractions(runtime);
  }

  @Test void forwardsOnlyTheVerifiedDomainAndKeepsRuntimeErrors() throws Exception {
    identity();
    var vectorState = mock(VectorRebuildStateDao.class);
    var vectors = new VectorRebuildService();
    ReflectionTestUtils.setField(vectors, "stateDao", vectorState);
    ReflectionTestUtils.setField(vectors, "rebuildTracker", new VectorRebuildTracker());
    var embeddings = mock(EmbeddingService.class);
    when(embeddings.selection("verified-domain")).thenReturn(new EmbeddingSelection("old", 2));
    ReflectionTestUtils.setField(vectors, "embeddingService", embeddings);
    ReflectionTestUtils.setField(controller, "vectors", vectors);
    when(runtime.json(eq("verified-domain"), anyString(), eq("/v1/models/settings"), eq("PUT"), any(), isNull()))
        .thenThrow(new AgentHttpException(400, "INVALID_REQUEST", "Default references a missing model"));
    var mvc = MockMvcBuilders.standaloneSetup(controller).build();
    mvc.perform(post("/model-settings/save").header("X-Domain-Id", "attacker-domain")
        .contentType(MediaType.APPLICATION_JSON).content("{\"models\":{},\"connections\":{},\"defaultModel\":\"missing\"}"))
        .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
    verify(runtime).json(eq("verified-domain"), anyString(), eq("/v1/models/settings"), eq("PUT"), any(), isNull());
    verify(vectorState, never()).save(anyString(), any());
  }

  @Test void optionsUseOnlyTheOwnersMinimalProjection() throws Exception {
    identity();
    when(runtime.json(eq("verified-domain"), anyString(), eq("/v1/models/options"), eq("GET"), isNull(), isNull()))
        .thenReturn(JSONObject.of("models", java.util.List.of(JSONObject.of("name", "qwen-main", "type", "chat")), "defaultModel", "qwen-main", "embeddingModel", null));
    MockMvcBuilders.standaloneSetup(controller).build().perform(get("/model-options"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.data.models[0].name").value("qwen-main"))
        .andExpect(jsonPath("$.data.models[0].apiKeys").doesNotExist());
  }

  @Test void requiresCurrentIdentityBeforeReadingOptions() throws Exception {
    when(access.authenticated(any())).thenThrow(new AgentHttpException(401,"UNAUTHENTICATED","Current identity required"));
    MockMvcBuilders.standaloneSetup(controller).build().perform(get("/model-options"))
        .andExpect(status().isUnauthorized());
    verifyNoInteractions(runtime);
  }

  @Test void asyncTestKeepsTheSafeErrorCode() throws Exception {
    identity();
    when(runtime.testModel(eq("verified-domain"),any())).thenReturn(java.util.concurrent.CompletableFuture.failedFuture(
        new AgentHttpException(502,"MODEL_TEST_FAILED","Model test failed")));
    var mvc=MockMvcBuilders.standaloneSetup(controller).build();
    var result=mvc.perform(post("/model-settings/test").contentType(MediaType.APPLICATION_JSON).content("{\"model\":{}}"))
        .andExpect(request().asyncStarted()).andReturn();
    mvc.perform(asyncDispatch(result)).andExpect(status().isBadGateway()).andExpect(jsonPath("$.code").value("MODEL_TEST_FAILED"));
  }

  @Test void asyncTestReturnsTheRuntimeResult() throws Exception {
    identity();
    when(runtime.testModel(eq("verified-domain"),any())).thenReturn(java.util.concurrent.CompletableFuture.completedFuture(
        JSONObject.of("type","chat","content","pong")));
    var mvc=MockMvcBuilders.standaloneSetup(controller).build();
    var result=mvc.perform(post("/model-settings/test").contentType(MediaType.APPLICATION_JSON).content("{\"model\":{}}"))
        .andExpect(request().asyncStarted()).andReturn();
    mvc.perform(asyncDispatch(result)).andExpect(status().isOk())
        .andExpect(jsonPath("$.success").value(true)).andExpect(jsonPath("$.data.content").value("pong"));
  }

  @Test void mvcModelReadExposesSystemLevelApplicationIdAsJsonNull() throws Exception {
    identity();
    var explainId = OntologyGenerationService.agentId("explain");
    when(jdbc.queryForList(anyString(), eq("verified-domain"), eq(explainId)))
        .thenReturn(java.util.List.of(java.util.Map.of("model_selection", "{\"modelId\":null}")));
    var service = new OntologyAgentModelSettings(jdbc, runtime);
    var mvc = MockMvcBuilders.standaloneSetup(new ModelSettingsController(runtime, access, service, management))
        .setMessageConverters(new org.springframework.http.converter.json.MappingJackson2HttpMessageConverter()).build();
    var result = mvc.perform(get("/ontology/ai/agent-models/" + explainId))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.data.applicationId").value(org.hamcrest.Matchers.nullValue()))
        .andReturn();
    assertTrue(result.getResponse().getContentAsString().contains("\"applicationId\":null"), result.getResponse().getContentAsString());
  }

  @Test void panelListAndDelegationCandidatesReturnApplicationNamesOnly() {
    var applications = mock(ApplicationCatalog.class);
    var names = Map.of("agents", "Agents", "ops", "Operations");
    when(applications.catalogueApplicationNames(eq(subject), any())).thenReturn(names);
    var listRead = controller.agentDefinitionPanelList(applications);
    var listed = (JSONObject) listRead.handler().read(subject, java.util.Map.of());
    assertEquals(names, listed.get("applicationNames"));
    assertFalse(listed.containsKey("retriever"));

    var delegationRead = controller.agentDefinitionDelegationCandidates(applications);
    var candidates = (JSONObject) delegationRead.handler().read(subject, java.util.Map.of());
    assertEquals(names, candidates.get("applicationNames"));
    assertFalse(candidates.containsKey("retriever"));
    verifyNoInteractions(agents, access, management, runtime);

    var directoryFailure = new IllegalStateException("Directory unavailable");
    when(applications.catalogueApplicationNames(eq(subject), any())).thenThrow(directoryFailure);
    assertSame(directoryFailure, assertThrows(IllegalStateException.class, () -> listRead.handler().read(subject, Map.of())));
  }

  @Test void panelRecordRequiresViewAndReadsSharingOnlyForEditorsOfTheStoredTarget() {
    var policies = mock(AuthorizationPolicies.class);
    var store = mock(JdbcAuthorizationStore.class);
    var applications = mock(ApplicationCatalog.class);
    var read = controller.agentDefinitionPanelRecord(authorization, policies, store, applications);
    var id = "11111111-1111-4111-8111-111111111111";
    var parameters = Map.<String, Object>of("primaryKey", id, "ownerId", "stored-author", "applicationId", "agents");
    var target = new ObjectTarget("verified-domain", Kind.AGENT, id);
    var facts = new OwnerFacts("stored-author", DefinitionState.PUBLISHED);
    var view = new ObjectAccess(target, Verb.VIEW, facts);
    var edit = new ObjectAccess(target, Verb.EDIT, facts);
    when(authorization.decide(subject, view)).thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "View required"));

    var denied = assertThrows(AgentHttpException.class, () -> read.handler().read(subject, parameters));
    assertEquals("View required", denied.getMessage());
    verify(authorization, never()).decide(subject, edit);
    verifyNoInteractions(policies, applications);

    when(authorization.decide(subject, view)).thenReturn(new Decision(true, null, null));
    when(authorization.decide(subject, edit)).thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "Edit required"));
    when(policies.canReadPolicies(subject)).thenReturn(false);
    when(applications.catalogueApplicationName(eq("agents"), eq(subject), any())).thenReturn("Agents");
    var readOnly = (JSONObject) read.handler().read(subject, parameters);
    assertFalse(readOnly.getBooleanValue("editable"));
    assertFalse(readOnly.getBooleanValue("canViewPermissions"));
    assertFalse(readOnly.containsKey("shared"));
    assertEquals("Agents", readOnly.getString("applicationName"));
    verify(policies).canReadPolicies(subject);

    when(authorization.decide(subject, edit)).thenReturn(new Decision(true, null, null));
    when(store.domainPolicy("verified-domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
    when(policies.domainUseGranted(target, "default")).thenReturn(true);
    var edited = (JSONObject) read.handler().read(subject, parameters);
    assertTrue(edited.getBooleanValue("editable"));
    assertTrue(edited.getBooleanValue("canViewPermissions"));
    assertTrue(edited.getBooleanValue("shared"));
    assertEquals("Agents", edited.getString("applicationName"));
    verify(policies).domainUseGranted(target, "default");
    verifyNoInteractions(agents, access, management, runtime);

    var refusal = new OwnerRefusal(null, "Application unavailable");
    when(applications.catalogueApplicationName(eq("agents"), eq(subject), any())).thenThrow(refusal);
    assertSame(refusal, assertThrows(OwnerRefusal.class, () -> read.handler().read(subject, parameters)));
    var invalid = Map.<String, Object>of("primaryKey", id, "ownerId", "stored-author", "applicationId", List.of("agents"));
    assertEquals(400, assertThrows(AgentHttpException.class, () -> read.handler().read(subject, invalid)).status());
  }

  @Test void panelRetrieverRecordUsesUnifiedStoredOwnerFactsWithoutSpecialModelRead() {
    var policies = mock(AuthorizationPolicies.class);
    var store = mock(JdbcAuthorizationStore.class);
    var applications = mock(ApplicationCatalog.class);
    var read = controller.agentDefinitionPanelRecord(authorization, policies, store, applications);
    var id = OntologyAgentStore.RETRIEVER;
    var parameters = new java.util.HashMap<String, Object>();
    parameters.put("primaryKey", id);
    parameters.put("ownerId", null);
    permit(Verb.VIEW, false);
    assertThrows(AgentHttpException.class, () -> read.handler().read(subject, parameters));
    verifyNoInteractions(agents, policies);

    permit(Verb.VIEW, true);
    permit(Verb.EDIT, true);
    when(store.domainPolicy("verified-domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
    when(policies.domainUseGranted(new ObjectTarget("verified-domain", Kind.AGENT, id), "default")).thenReturn(false);
    var result = (JSONObject) read.handler().read(subject, parameters);
    assertEquals(false, result.getBoolean("shared"));
    assertTrue(result.getBooleanValue("canViewPermissions"));
    assertTrue(result.getBooleanValue("editable"));
    assertFalse(result.containsKey("retriever"));
    assertFalse(result.containsKey("applicationName"));
    verifyNoInteractions(agents, access, management, runtime, applications);
  }

  @Test void agentDeletionAvailabilityUsesOnlyEditOnTheStoredAgentInTheVerifiedDomain() {
    var read = controller.agentDefinitionDeleteAvailability(authorization);
    var id = "11111111-1111-4111-8111-111111111111";
    var parameters = Map.<String, Object>of("primaryKey", id, "ownerId", "stored-author");
    var edit = new ObjectAccess(new ObjectTarget("verified-domain", Kind.AGENT, id), Verb.EDIT,
        new OwnerFacts("stored-author", DefinitionState.PUBLISHED));
    when(authorization.decide(subject, edit)).thenReturn(
        new Decision(false, "OBJECT_FORBIDDEN", "Edit required"), new Decision(true, null, null));

    assertEquals(false, read.handler().read(subject, parameters));
    assertEquals(true, read.handler().read(subject, parameters));
    var invalid = Map.<String, Object>of("primaryKey", id, "ownerId", " ");
    assertEquals(400, assertThrows(AgentHttpException.class, () -> read.handler().read(subject, invalid)).status());
    verify(authorization, times(2)).decide(subject, edit);
    verifyNoMoreInteractions(authorization);
    verifyNoInteractions(agents, access, management, runtime);
  }

  @Test void modelingTasksListAndSaveUseManagementAuthorizationOnly() throws Exception {
    identity();
    var mvc = MockMvcBuilders.standaloneSetup(controller).build();
    var explainId = OntologyGenerationService.agentId("explain");
    when(agents.list("verified-domain")).thenReturn(JSONObject.of("agents", java.util.List.of()));
    when(agents.save(eq("verified-domain"), eq(explainId), any()))
        .thenReturn(JSONObject.of("id", explainId));
    mvc.perform(get("/ontology/ai/agent-models")).andExpect(status().isOk());
    verify(agents).list("verified-domain");
    mvc.perform(put("/ontology/ai/agent-models/" + explainId)
        .contentType(MediaType.APPLICATION_JSON).content("{\"modelSelection\":{\"modelId\":null}}"))
        .andExpect(status().isOk());
    verifyNoInteractions(authorization);
  }

  private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
  private final String explainId = OntologyGenerationService.agentId("explain");

  private MockMvc selectionMvc(String storedSelection) throws Exception {
    identity();
    when(runtime.checkChatModelSelection("verified-domain", "alt1", "low"))
        .thenReturn(new AgentRuntimeClient.ChatModelSelectionCheck(true, true));
    when(runtime.checkChatModelSelection("verified-domain", null, "high"))
        .thenReturn(new AgentRuntimeClient.ChatModelSelectionCheck(true, false));
    when(runtime.checkChatModelSelection("verified-domain", "missing", null))
        .thenReturn(new AgentRuntimeClient.ChatModelSelectionCheck(false, true));
    when(jdbc.queryForList(anyString(), eq("verified-domain"), eq(explainId)))
        .thenReturn(java.util.List.of(java.util.Map.of("model_selection", storedSelection)));
    // Exercise MVC deserialization and the real selection service, mocking only its dependencies.
    var service = new OntologyAgentModelSettings(jdbc, runtime);
    return MockMvcBuilders.standaloneSetup(new ModelSettingsController(runtime, access, service, management)).build();
  }

  @Test void mvcSavesAnExistingModelUsingTheVerifiedDomain() throws Exception {
    selectionMvc("{\"modelId\":\"alt1\",\"reasoningLevel\":\"low\"}")
        .perform(put("/ontology/ai/agent-models/" + explainId)
            .header("X-Domain-Id", "untrusted-domain")
            .contentType(MediaType.APPLICATION_JSON).content("{\"modelSelection\":{\"modelId\":\"alt1\",\"reasoningLevel\":\"low\"}}"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.data.modelSelection.modelId").value("alt1"))
        .andExpect(jsonPath("$.data.modelSelection.reasoningLevel").value("low"));
    var saved = ArgumentCaptor.forClass(String.class);
    verify(jdbc).update(anyString(), eq("verified-domain"), eq(explainId), saved.capture());
    assertEquals("alt1", JSONObject.parseObject(saved.getValue()).getString("modelId"));
    assertEquals("low", JSONObject.parseObject(saved.getValue()).getString("reasoningLevel"));
  }

  @Test void mvcSavesNullAsTheDomainDefault() throws Exception {
    selectionMvc("{\"modelId\":null}")
        .perform(put("/ontology/ai/agent-models/" + explainId)
            .contentType(MediaType.APPLICATION_JSON).content("{\"modelSelection\":{\"modelId\":null}}"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.data.modelSelection.modelId").value(org.hamcrest.Matchers.nullValue()));
    var saved = ArgumentCaptor.forClass(String.class);
    verify(jdbc).update(anyString(), eq("verified-domain"), eq(explainId), saved.capture());
    assertTrue(JSONObject.parseObject(saved.getValue()).containsKey("modelId"), saved.getValue());
    assertNull(JSONObject.parseObject(saved.getValue()).getString("modelId"), saved.getValue());
    assertFalse(JSONObject.parseObject(saved.getValue()).containsKey("reasoningLevel"));
    verifyNoInteractions(runtime);
  }

  @Test void mvcRejectsUnsupportedReasoningForTheDomainDefaultBeforeWriting() throws Exception {
    selectionMvc("{\"modelId\":null}")
        .perform(put("/ontology/ai/agent-models/" + explainId)
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"modelSelection\":{\"modelId\":null,\"reasoningLevel\":\"high\"}}"))
        .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
    verifyNoInteractions(jdbc);
  }

  @Test void mvcRejectsAMissingModelBeforeWriting() throws Exception {
    selectionMvc("{\"modelId\":null}")
        .perform(put("/ontology/ai/agent-models/" + explainId)
            .contentType(MediaType.APPLICATION_JSON).content("{\"modelSelection\":{\"modelId\":\"missing\"}}"))
        .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
    verifyNoInteractions(jdbc);
  }

  @Test void mvcRejectsRetrieverAndUnknownAgentsBeforeReadingModels() throws Exception {
    selectionMvc("{\"modelId\":null}")
        .perform(put("/ontology/ai/agent-models/" + OntologyAgentStore.RETRIEVER)
            .contentType(MediaType.APPLICATION_JSON).content("{\"modelSelection\":{\"modelId\":\"alt1\"}}"))
        .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("NOT_FOUND"));
    selectionMvc("{\"modelId\":null}")
        .perform(put("/ontology/ai/agent-models/00000000-0000-4000-8000-000000000000")
            .contentType(MediaType.APPLICATION_JSON).content("{\"modelSelection\":{\"modelId\":\"alt1\"}}"))
        .andExpect(status().isNotFound()).andExpect(jsonPath("$.code").value("NOT_FOUND"));
    verifyNoInteractions(jdbc, runtime);
  }

  @Test void mvcModelTestPreservesTheDraftTimeoutThroughDeserialization() throws Exception {
    identity();
    var transport = mock(java.net.http.HttpClient.class);
    @SuppressWarnings("unchecked")
    var response = (java.net.http.HttpResponse<String>) mock(java.net.http.HttpResponse.class);
    when(response.statusCode()).thenReturn(200);
    when(response.body()).thenReturn("{\"content\":\"connected\"}");
    when(transport.sendAsync(any(java.net.http.HttpRequest.class), org.mockito.ArgumentMatchers.<java.net.http.HttpResponse.BodyHandler<String>>any()))
        .thenReturn(java.util.concurrent.CompletableFuture.completedFuture(response));
    var client = new AgentRuntimeClient("http://runtime.invalid", "fixture-host-token", "http://ontology.invalid");
    ReflectionTestUtils.setField(client, "http", transport);
    var mvc = MockMvcBuilders.standaloneSetup(new ModelSettingsController(client, access, agents, management)).build();
    var result = mvc.perform(post("/model-settings/test").contentType(MediaType.APPLICATION_JSON)
        .content("{\"model\":{\"type\":\"chat\",\"timeoutSeconds\":25,\"maxRetries\":0}}"))
        .andExpect(request().asyncStarted()).andReturn();
    mvc.perform(asyncDispatch(result)).andExpect(status().isOk()).andExpect(jsonPath("$.data.content").value("connected"));
    var sent = org.mockito.ArgumentCaptor.forClass(java.net.http.HttpRequest.class);
    verify(transport).sendAsync(sent.capture(), org.mockito.ArgumentMatchers.<java.net.http.HttpResponse.BodyHandler<String>>any());
    assertEquals(java.time.Duration.ofSeconds(35), sent.getValue().timeout().orElseThrow());
  }

  private static final String PANEL_MODELS = "/internal/panel/model-settings/";
  private static final String DOMAIN = "verified-domain";

  private MockMvc modelOperations() throws Exception {
    identity();
    permit(Verb.VIEW, true);
    var stored = JSONObject.parseObject("""
        {
          "connections":{"provider":{"provider":"openai","apiKey":"******"}},
          "models":{
            "chat":{"model":"chat","type":"chat","connection":"provider"},
            "alternate":{"model":"other","type":"chat","connection":"provider"},
            "embed":{"model":"embed","type":"embedding","connection":"provider","dimensions":1536}
          },
          "defaultModel":"chat","embeddingModel":"embed",
          "providers":{"openai":{"supportsEmbeddings":true,"requiresApiBase":false}}
        }
        """);
    when(runtime.json(DOMAIN, "model-settings", "/v1/models/settings", "GET", null, null)).thenReturn(stored);
    when(runtime.json(eq(DOMAIN), eq("model-settings"), eq("/v1/models/settings"), eq("PUT"), any(), isNull()))
        .thenAnswer(call -> call.getArgument(4));
    when(agents.list(DOMAIN)).thenReturn(JSONObject.parseObject("""
        {"agents":[{"id":"task","kind":"quality","modelSelection":{"modelId":"chat"}},
                   {"id":"%s","kind":"explain","modelSelection":{"modelId":"chat"}}]}
        """.formatted(explainId)));
    var vectorSave = mock(VectorRebuildService.class);
    when(vectorSave.saveModelSettings(eq(DOMAIN), any())).thenAnswer(call ->
        call.<VectorRebuildTracker.Change<JSONObject, Exception>>getArgument(1).run());
    ReflectionTestUtils.setField(controller, "vectors", vectorSave);
    var lang = (LangService) (locale, key) -> "panels.modelSettings.usage.tasks.quality.label".equals(key) ? "Quality check" : key;
    ReflectionTestUtils.setField(controller, "modelUsagePanel", new ModelUsagePanelReads(lang, new ChatModelChoices(lang)));
    return MockMvcBuilders.standaloneSetup(controller).build();
  }

  private static org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder panelRequest(String action, String input) {
    return post(PANEL_MODELS + action).header("X-Domain-Id", "other-domain")
        .contentType(MediaType.APPLICATION_JSON).content(input);
  }

  private JSONObject savedSettings() throws Exception {
    var body = ArgumentCaptor.forClass(JSONObject.class);
    verify(runtime).json(eq(DOMAIN), eq("model-settings"), eq("/v1/models/settings"), eq("PUT"), body.capture(), isNull());
    return body.getValue();
  }

  @Test void panelConnectionEditUsesOnlySubmittedFieldsAndDoesNotReturnCredentials() throws Exception {
    var mvc = modelOperations();
    var receipt = mvc.perform(panelRequest("save-connection", """
        {"target":{"kind":"object","objectType":"platform:ModelConnection","primaryKey":"provider"},
         "input":{"values":{"apiBase":"https://proxy.example.com/v1","apiKey":"sk-fixture-replacement"},
                  "submittedFields":["/apiBase"]}}
        """)).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("success"))
        .andExpect(jsonPath("$.data.id").value("provider")).andReturn().getResponse().getContentAsString();
    var connection = savedSettings().getJSONObject("connections").getJSONObject("provider");
    assertEquals("https://proxy.example.com/v1", connection.getString("apiBase"));
    assertTrue("******".equals(connection.getString("apiKey")), "The held credential must reach the runtime masked");
    assertFalse(receipt.contains("apiKey") || receipt.contains("sk-fixture-replacement"));
  }

  @Test void panelModelImpactAndSaveUseTheSameSubmittedFields() throws Exception {
    var mvc = modelOperations();
    String call = """
        {"target":{"kind":"object","objectType":"platform:ModelEntry","primaryKey":"embed"},
         "input":{"values":{"sendDimensions":false,"dimensions":2048},"submittedFields":["/sendDimensions"]}}
        """;
    mvc.perform(panelRequest("impact/save-model", "{\"calls\":[" + call + "]}"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.data").hasJsonPath()).andExpect(jsonPath("$.data").isEmpty());
    var actualImpact = call.replace("[\"/sendDimensions\"]", "[\"/dimensions\"]");
    mvc.perform(panelRequest("impact/save-model", "{\"calls\":[" + actualImpact + "]}"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.data.total").value(1));
    mvc.perform(panelRequest("save-model", call)).andExpect(status().isOk())
        .andExpect(jsonPath("$.data.connection").value("provider"));
    var saved = savedSettings().getJSONObject("models").getJSONObject("embed");
    assertEquals(1536, saved.getIntValue("dimensions"));
    assertFalse(saved.getBooleanValue("sendDimensions"));
  }

  @ParameterizedTest
  @ValueSource(strings = {"en", "zh-CN"})
  void panelUsageSaveAcknowledgesTheConfirmedDefaultAndEarlierTaskWhenLaterTaskIsRefused(String language) throws Exception {
    var mvc = modelOperations();
    var languagePack = new LangServiceImpl();
    var entries = com.alibaba.fastjson2.JSON.parseArray(Files.readString(Path.of("conf-defaults/lang", language + ".json")));
    ReflectionTestUtils.setField(languagePack, "langMap", Map.of(language, entries));
    ReflectionTestUtils.setField(controller, "modelUsagePanel",
        new ModelUsagePanelReads(languagePack, new ChatModelChoices(languagePack)));
    when(runtime.checkChatModelSelections(eq(DOMAIN), anyList()))
        .thenReturn(List.of(new AgentRuntimeClient.ChatModelSelectionCheck(true, true)));
    when(agents.save(eq(DOMAIN), eq("task"), any())).thenReturn(JSONObject.parseObject("""
        {"id":"task","kind":"quality","modelSelection":{"modelId":"alternate"}}
        """));
    when(agents.save(eq(DOMAIN), eq(explainId), any()))
        .thenThrow(new AgentHttpException(403, "OBJECT_FORBIDDEN", "Agent permission is required"));
    String explainLabel = languagePack.get(language, "panels.modelSettings.usage.tasks.explain.label");
    String message = "zh-CN".equals(language)
        ? "已保存域默认对话模型、问题质量检查。未能保存「" + explainLabel + "」（Agent permission is required）。"
        : "Saved Domain default chat model, Question quality check. Could not save " + explainLabel + " (Agent permission is required).";
    mvc.perform(panelRequest("save-usage", """
        {"target":{"kind":"object","objectType":"platform:ModelUsage","primaryKey":"domain"},
         "input":{"values":{"defaultSelection":{"modelId":"alternate"},
                            "taskSelections":{"quality":{"modelId":"alternate"},"explain":{"modelId":null}}},
                  "submittedFields":["/defaultSelection","/taskSelections"]}}
        """).locale(Locale.forLanguageTag(language))).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("refusal"))
        .andExpect(jsonPath("$.message").value(message))
        .andExpect(jsonPath("$.errors[0].message").value(message))
        .andExpect(jsonPath("$.code").value("OBJECT_FORBIDDEN"))
        .andExpect(jsonPath("$.errors[0].field").value("/taskSelections/explain"))
        .andExpect(jsonPath("$.savedFields['/defaultSelection'].modelId").value("alternate"))
        .andExpect(jsonPath("$.savedFields['/taskSelections/quality'].modelId").value("alternate"))
        .andExpect(jsonPath("$.savedFields['/taskSelections/explain']").doesNotExist())
        .andExpect(jsonPath("$.savedFields['/embeddingModel']").doesNotExist())
        .andExpect(jsonPath("$.affected").doesNotExist());

    var ordered = inOrder(runtime, agents);
    ordered.verify(runtime).json(eq(DOMAIN), eq("model-settings"), eq("/v1/models/settings"), eq("PUT"), any(), isNull());
    ordered.verify(agents).save(eq(DOMAIN), eq("task"), any());
    ordered.verify(agents).save(eq(DOMAIN), eq(explainId), any());
    assertEquals("embed", savedSettings().getString("embeddingModel"));
  }

  @Test void usageAndVectorRebuildUseTheSameOwnerTitleInEightLanguages() throws Exception {
    var mvc = modelOperations();
    var state = new VectorRebuildStatus();
    state.setCanRebuild(true);
    for (String language : List.of("en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar")) {
      var locale = Locale.forLanguageTag(language);
      var vectorImpact = VectorRebuildOperations.impact(state, locale);
      String label = vectorImpact.getJSONArray("objects").getJSONObject(0).getString("label");
      mvc.perform(panelRequest("impact/save-usage", """
          {"calls":[{"target":{"kind":"object","objectType":"platform:ModelUsage","primaryKey":"domain"},
                     "input":{"values":{"defaultSelection":{"modelId":"alternate"}},
                              "submittedFields":["/defaultSelection"]}}]}
          """).locale(locale)).andExpect(status().isOk()).andExpect(jsonPath("$.data.objects[0].label").value(label));
    }
    verify(runtime, never()).json(any(), any(), any(), eq("PUT"), any(), any());
  }

  @Test void panelUsageSaveKeepsTheOriginalRefusalMessageWhenNoFieldWasSaved() throws Exception {
    var mvc = modelOperations();
    when(agents.save(eq(DOMAIN), eq(explainId), any()))
        .thenThrow(new AgentHttpException(409, "MODEL_SELECTION_REFUSED", "The requested model selection was refused"));
    mvc.perform(panelRequest("save-usage", """
        {"target":{"kind":"object","objectType":"platform:ModelUsage","primaryKey":"domain"},
         "input":{"values":{"taskSelections":{"explain":{"modelId":null}}},
                  "submittedFields":["/taskSelections/explain"]}}
        """)).andExpect(status().isOk())
        .andExpect(jsonPath("$.kind").value("refusal"))
        .andExpect(jsonPath("$.message").value("The requested model selection was refused"))
        .andExpect(jsonPath("$.errors[0].field").value("/taskSelections/explain"))
        .andExpect(jsonPath("$.errors[0].message").value("The requested model selection was refused"))
        .andExpect(jsonPath("$.savedFields").doesNotExist());
    verify(runtime, never()).json(any(), any(), any(), eq("PUT"), any(), any());
    verify(agents).save(eq(DOMAIN), eq(explainId), any());
  }

  @Test void panelDiscoveryAndModelTestKeepThePublicReadResultAndSameDomainCredentials() throws Exception {
    var mvc = modelOperations();
    when(runtime.json(eq(DOMAIN), eq("model-discovery"), eq("/v1/models/discover"), eq("POST"), any(), isNull()))
        .thenReturn(JSONObject.parseObject("{\"models\":[{\"id\":\"candidate\"}]}"));
    mvc.perform(panelRequest("discover", """
        {"draft":{"name":"provider","provider":"openai","apiKey":""}}
        """)).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("success"))
        .andExpect(jsonPath("$.data.kind").value("json"))
        .andExpect(jsonPath("$.data.value.models[0].id").value("candidate"));
    when(runtime.testModel(eq(DOMAIN), any())).thenReturn(java.util.concurrent.CompletableFuture.completedFuture(
        JSONObject.of("type", "embedding", "dimensions", 1536)));
    var async = mvc.perform(panelRequest("test", "{\"modelName\":\"embed\"}"))
        .andExpect(request().asyncStarted()).andReturn();
    mvc.perform(asyncDispatch(async)).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("success"))
        .andExpect(jsonPath("$.data.kind").value("json"))
        .andExpect(jsonPath("$.data.value.dimensions").value(1536));
    var body = ArgumentCaptor.forClass(JSONObject.class);
    verify(runtime).testModel(eq(DOMAIN), body.capture());
    assertEquals("provider", body.getValue().getString("connectionName"));
    assertTrue("******".equals(body.getValue().getJSONObject("connection").getString("apiKey")),
        "The test must pass the saved credential as a mask");
  }

  @Test void panelDeleteConnectionClearsItsModelsAndDomainDefaultsWithTheExistingImpact() throws Exception {
    var mvc = modelOperations();
    String call = """
        {"target":{"kind":"object","objectType":"platform:ModelConnection","primaryKey":"provider"},"input":{}}
        """;
    var impact = mvc.perform(panelRequest("impact/delete-connection", "{\"calls\":[" + call + "]}"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.data.total").value(1))
        .andReturn().getResponse().getContentAsString();
    assertTrue(impact.contains("Quality check") && impact.contains("embed"));
    verify(runtime, never()).json(any(), any(), any(), eq("PUT"), any(), any());
    mvc.perform(panelRequest("delete-connection", call)).andExpect(status().isOk())
        .andExpect(jsonPath("$.kind").value("success"));
    var saved = savedSettings();
    assertTrue(saved.getJSONObject("models").isEmpty());
    assertNull(saved.get("defaultModel"));
    assertNull(saved.get("embeddingModel"));
  }

  @Test void panelModelCreationDeclaresTheNewIdentityAndUsesTheOwningConnection() throws Exception {
    var mvc = modelOperations();
    mvc.perform(panelRequest("add-model", """
        {"target":{"kind":"object","objectType":"platform:ModelConnection","primaryKey":"provider"},
         "input":{"values":{"name":"new","model":"upstream","type":"chat","responseMode":"complete"}}}
        """)).andExpect(status().isOk()).andExpect(jsonPath("$.data.id").value("new"));
    var entry = savedSettings().getJSONObject("models").getJSONObject("new");
    assertEquals("provider", entry.getString("connection"));
    assertEquals("complete", entry.getString("responseMode"));
  }

  @Test void panelCreatesVisionModelWithoutDroppingDirectoryCapabilities() throws Exception {
    var mvc = modelOperations();
    when(runtime.json(eq(DOMAIN), eq("model-describe"), eq("/v1/models/describe"), eq("POST"), any(), isNull()))
        .thenReturn(JSONObject.parseObject("""
            {"description":{"directoryCapabilities":["toolUse"],"capabilities":["toolUse"]},"preview":[]}
            """));
    mvc.perform(panelRequest("add-model", """
        {"target":{"kind":"object","objectType":"platform:ModelConnection","primaryKey":"provider"},
         "input":{"values":{"name":"visual","model":"image-capable-upstream","type":"vision"}}}
        """)).andExpect(status().isOk()).andExpect(jsonPath("$.data.id").value("visual"));
    var entry = savedSettings().getJSONObject("models").getJSONObject("visual");
    assertEquals("chat", entry.getString("type"));
    assertEquals(List.of("toolUse", "vision"), entry.getJSONObject("overrides").getJSONArray("capabilities"));
  }

  @Test void panelDeleteModelKeepsOtherModelsAndReturnsTheConnectionToRefresh() throws Exception {
    var mvc = modelOperations();
    mvc.perform(panelRequest("delete-model", """
        {"target":{"kind":"object","objectType":"platform:ModelEntry","primaryKey":"chat"},"input":{}}
        """)).andExpect(status().isOk()).andExpect(jsonPath("$.data.connection").value("provider"));
    var saved = savedSettings();
    assertNull(saved.getJSONObject("models").get("chat"));
    assertTrue(saved.getJSONObject("models").containsKey("alternate"));
    assertNull(saved.get("defaultModel"));
    assertEquals("embed", saved.getString("embeddingModel"));
  }

  @Test void panelSaveValidatesConnectionAndModelFieldsInTheRequestLocale() throws Exception {
    var mvc = modelOperations();
    mvc.perform(panelRequest("save-connection", """
        {"target":{"kind":"draft"},"input":{"values":{"name":"","provider":"openai","apiKey":""}}}
        """).locale(java.util.Locale.SIMPLIFIED_CHINESE)).andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value("INVALID_CONNECTION"))
        .andExpect(jsonPath("$.errors[0].field").value("/name"))
        .andExpect(jsonPath("$.errors[1].message").value("请填写 API 密钥。"));
    mvc.perform(panelRequest("save-model", """
        {"target":{"kind":"object","objectType":"platform:ModelEntry","primaryKey":"embed"},
         "input":{"values":{"dimensions":null}}}
        """).locale(java.util.Locale.SIMPLIFIED_CHINESE)).andExpect(status().isOk())
        .andExpect(jsonPath("$.code").value("INVALID_MODEL"))
        .andExpect(jsonPath("$.errors[0].field").value("/dimensions"))
        .andExpect(jsonPath("$.errors[0].message").value("此项必填。"));
    verify(runtime, never()).json(any(), any(), any(), eq("PUT"), any(), any());
  }

  @Test void panelModelRenameRetargetsTheDomainDefaultAndUsesTheCurrentDirectory() throws Exception {
    var mvc = modelOperations();
    when(runtime.json(eq(DOMAIN), eq("model-describe"), eq("/v1/models/describe"), eq("POST"), any(), isNull()))
        .thenReturn(JSONObject.parseObject("""
            {"description":{"directoryCapabilities":["reasoning","toolUse"],"directoryReasoningLevels":["low","none"],
                            "directoryWire":{"ref":"example-wire"}},"preview":[]}
            """));
    String call = """
        {"target":{"kind":"object","objectType":"platform:ModelEntry","primaryKey":"chat"},
         "input":{"values":{"name":"renamed","model":"upstream","capabilities":["toolUse","reasoning"],
                            "reasoningLevels":["none","low"],"reasoningWire":"example-wire",
                            "directoryValues":{"capabilities":[]}}}}
        """;
    mvc.perform(panelRequest("impact/save-model", "{\"calls\":[" + call + "]}"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.data.objects[0].target.primaryKey").value("chat"));
    mvc.perform(panelRequest("save-model", call)).andExpect(status().isOk()).andExpect(jsonPath("$.data.id").value("renamed"));
    var saved = savedSettings();
    assertEquals("renamed", saved.getString("defaultModel"));
    assertNull(saved.getJSONObject("models").getJSONObject("renamed").get("overrides"));
    verify(management).require("settings.models.test");
    verify(agents, never()).save(any(), any(), any());
  }

  @Test void panelModelRejectsNonObjectRequestParametersAndKeepsExplicitEmptyOverrides() throws Exception {
    var mvc = modelOperations();
    mvc.perform(panelRequest("save-model", """
        {"target":{"kind":"object","objectType":"platform:ModelEntry","primaryKey":"chat"},
         "input":{"values":{"additionalRequestParameters":"[]"}}}
        """)).andExpect(status().isOk())
        .andExpect(jsonPath("$.errors[0].field").value("/additionalRequestParameters"));
    when(runtime.json(eq(DOMAIN), eq("model-describe"), eq("/v1/models/describe"), eq("POST"), any(), isNull()))
        .thenReturn(JSONObject.parseObject("""
            {"description":{"directoryCapabilities":["reasoning"],"directoryReasoningLevels":["low"]},"preview":[]}
            """));
    mvc.perform(panelRequest("save-model", """
        {"target":{"kind":"object","objectType":"platform:ModelEntry","primaryKey":"chat"},
         "input":{"values":{"capabilities":[],"reasoningLevels":[],"additionalRequestParameters":%s}}}
        """.formatted(com.alibaba.fastjson2.JSON.toJSONString("{\"stop\":[null]}")))).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("success"));
    var saved = savedSettings().getJSONObject("models").getJSONObject("chat");
    assertEquals(List.of(), saved.getJSONObject("overrides").get("capabilities"));
    assertEquals(List.of(), saved.getJSONObject("overrides").get("reasoningLevels"));
    assertNull(saved.getJSONObject("additionalRequestParameters").getJSONArray("stop").getFirst());
  }

  @Test void panelUsageClearAndInvalidFollowingLevelPreserveUnchangedTaskSelections() throws Exception {
    var mvc = modelOperations();
    String target = "{\"kind\":\"object\",\"objectType\":\"platform:ModelUsage\",\"primaryKey\":\"domain\"}";
    mvc.perform(panelRequest("save-usage", """
        {"target":%s,"input":{"values":{"taskSelections":{"quality":{"modelId":null,"reasoningLevel":"default"}}},
         "submittedFields":["/taskSelections/quality"]}}
        """.formatted(target))).andExpect(status().isOk())
        .andExpect(jsonPath("$.errors[0].field").value("/taskSelections/quality"));
    mvc.perform(panelRequest("save-usage", """
        {"target":%s,"input":{"values":{"embeddingModel":"@none"},
         "submittedFields":["/defaultSelection","/embeddingModel"]}}
        """.formatted(target))).andExpect(status().isOk())
        .andExpect(jsonPath("$.data.embeddingModel").value("@none"))
        .andExpect(jsonPath("$.data.taskSelections.quality.modelId").value("chat"));
    var saved = savedSettings();
    assertNull(saved.get("defaultModel"));
    assertNull(saved.get("embeddingModel"));
    verify(agents, never()).save(any(), any(), any());
  }

  @Test void panelReadsAdaptTheOwnersErrorWhileTheExistingApiKeepsItsErrorEnvelope() throws Exception {
    var mvc = modelOperations();
    when(runtime.json(eq(DOMAIN), eq("model-discovery"), eq("/v1/models/discover"), eq("POST"), any(), isNull()))
        .thenThrow(new AgentHttpException(422, "MODEL_DISCOVERY_FAILED", "Provider refused discovery"));
    mvc.perform(panelRequest("discover", """
        {"draft":{"name":"provider","provider":"openai"}}
        """)).andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.kind").value("refusal"))
        .andExpect(jsonPath("$.code").value("MODEL_DISCOVERY_FAILED"))
        .andExpect(jsonPath("$.message").value("Provider refused discovery"))
        .andExpect(jsonPath("$.error").doesNotExist());
    mvc.perform(post("/model-settings/discover").contentType(MediaType.APPLICATION_JSON).content("{}"))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.success").value(false))
        .andExpect(jsonPath("$.code").value("MODEL_DISCOVERY_FAILED"));

    when(runtime.json(eq(DOMAIN), eq("model-discovery"), eq("/v1/models/discover"), eq("POST"), any(), isNull()))
        .thenThrow(new AgentHttpException(200, "MODEL_DISCOVERY_FAILED", "Provider refused discovery"));
    mvc.perform(panelRequest("discover", """
        {"draft":{"name":"provider","provider":"openai"}}
        """)).andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.kind").value("refusal"))
        .andExpect(jsonPath("$.code").value("MODEL_DISCOVERY_FAILED"));
    mvc.perform(post("/model-settings/discover").contentType(MediaType.APPLICATION_JSON).content("{}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.success").value(false))
        .andExpect(jsonPath("$.code").value("MODEL_DISCOVERY_FAILED"));

    when(runtime.testModel(eq(DOMAIN), any())).thenReturn(java.util.concurrent.CompletableFuture.failedFuture(
        new AgentHttpException(429, "MODEL_TEST_FAILED", "Provider refused the test")));
    var test = mvc.perform(panelRequest("test", "{\"modelName\":\"chat\"}"))
        .andExpect(request().asyncStarted()).andReturn();
    mvc.perform(asyncDispatch(test)).andExpect(status().isTooManyRequests())
        .andExpect(jsonPath("$.kind").value("refusal"))
        .andExpect(jsonPath("$.code").value("MODEL_TEST_FAILED"))
        .andExpect(jsonPath("$.message").value("Provider refused the test"));
  }

  @Test void panelReadAndWriteKeepTheTopLevelAuthenticationErrorForTheSharedExecutor() throws Exception {
    var mvc = modelOperations();
    when(management.require("settings.models.discover")).thenThrow(new ResponseStatusException(
        org.springframework.http.HttpStatus.UNAUTHORIZED, "Current identity is required"));
    mvc.perform(panelRequest("discover", """
        {"draft":{"name":"provider","provider":"openai"}}
        """)).andExpect(status().isUnauthorized())
        .andExpect(jsonPath("$.success").value(false)).andExpect(jsonPath("$.code").value("UNAUTHENTICATED"))
        .andExpect(jsonPath("$.message").value("Current identity is required"))
        .andExpect(jsonPath("$.error").doesNotExist());

    when(management.require("settings.models.change")).thenThrow(new ResponseStatusException(
        org.springframework.http.HttpStatus.FORBIDDEN, "Model modification is required"));
    mvc.perform(panelRequest("save-connection", """
        {"target":{"kind":"object","objectType":"platform:ModelConnection","primaryKey":"provider"},
         "input":{"values":{"apiBase":"https://proxy.example.com/v1"},"submittedFields":["/apiBase"]}}
        """)).andExpect(status().isForbidden())
        .andExpect(jsonPath("$.success").value(false)).andExpect(jsonPath("$.code").value("FORBIDDEN"))
        .andExpect(jsonPath("$.message").value("Model modification is required"))
        .andExpect(jsonPath("$.savedFields").doesNotExist());
    verify(runtime, never()).json(any(), any(), any(), eq("PUT"), any(), any());
  }

  @Test void modelUsageFormLocalizesEveryCatalogTaskInEightLanguagesWithoutRawKeys() throws Exception {
    when(runtime.json("verified-domain", "model-settings", "/v1/models/settings", "GET", null, null))
        .thenReturn(JSONObject.parseObject("""
            {"models":{"chat":{"connection":"one","model":"chat","type":"chat"}},"defaultModel":"chat",
              "descriptions":{"chat":{"levels":[]}}}
            """));
    var catalogService = new OntologyAgentModelSettings(mock(JdbcTemplate.class), runtime);
    var listed = catalogService.list("verified-domain");
    when(agents.list("verified-domain")).thenReturn(listed);
    var expectedKinds = OntologyAgentModelSettings.availableAgents().stream()
        .map(OntologyAgentModelSettings.Agent::kind)
        .toList();
    assertFalse(expectedKinds.contains("action"));

    try {
      for (String language : List.of("en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar")) {
        var languagePack = new LangServiceImpl();
        var entries = com.alibaba.fastjson2.JSON.parseArray(Files.readString(Path.of("conf-defaults/lang", language + ".json")));
        ReflectionTestUtils.setField(languagePack, "langMap", Map.of(language, entries));
        var panel = new ModelUsagePanelReads(languagePack, new ChatModelChoices(languagePack));
        org.springframework.context.i18n.LocaleContextHolder.setLocale(Locale.forLanguageTag(language));
        var form = (JSONObject) controller.modelUsagePanelForm(panel).handler().read(subject, Map.of("primaryKey", "domain"));
        var taskFields = form.getJSONArray("fields").stream()
            .map(JSONObject.class::cast)
            .filter(field -> field.getString("path").startsWith("/taskSelections/"))
            .toList();
        assertEquals(expectedKinds,
            taskFields.stream().map(field -> field.getString("path").substring("/taskSelections/".length())).toList(),
            language + " task fields must match owner catalog");
        for (var taskField : taskFields) {
          String label = taskField.getString("label");
          String help = taskField.getString("help");
          assertNotNull(label, language + " " + taskField.getString("path") + " label");
          assertNotNull(help, language + " " + taskField.getString("path") + " help");
          assertFalse(label.isBlank() || label.startsWith("panels.modelSettings."), language + " raw label: " + label);
          assertFalse(help.isBlank() || help.startsWith("panels.modelSettings."), language + " raw help: " + help);
        }
      }
    } finally {
      org.springframework.context.i18n.LocaleContextHolder.resetLocaleContext();
    }
  }
}
