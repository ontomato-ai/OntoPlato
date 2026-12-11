package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.ModelSettingsPanelCopy;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.DefinitionState;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.OwnerFacts;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.agent.*;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementOperations.Operation;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.AgentExecutionSettings;
import jakarta.servlet.http.HttpServletRequest;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.controller.ModelSettingsPanelOperations.*;
import static io.ontomato.dataengine.controller.ModelSettingsPanelValues.*;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletionException;
import java.util.function.Function;
import org.springframework.context.annotation.Bean;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.context.request.async.DeferredResult;
import org.springframework.web.server.ResponseStatusException;

/** Owns configuration of the model library and ontology agent model selections. */
@lombok.extern.slf4j.Slf4j
@RestController
@Owned
public class ModelSettingsController {

  private static final String READ = "settings.models.read";
  static final String CHANGE = "settings.models.change";
  static final String DISCOVER = "settings.models.discover";
  static final String TEST = "settings.models.test";
  private static final String AGENTS_READ = "settings.agent-models.read";
  private static final String AGENTS_CHANGE = "settings.agent-models.change";

  @Component
  public static final class Operations implements ManagementOperations.Contributor {
      @Override
      public List<Operation> managementOperations() {
          return List.of(
              new Operation(READ, "Read model library settings", ManagementOperations.Access.READ),
              new Operation(CHANGE, "Change model library settings", ManagementOperations.Access.CHANGE),
              new Operation(DISCOVER, "Discover models", ManagementOperations.Access.CHANGE),
              new Operation(TEST, "Test a model connection", ManagementOperations.Access.CHANGE),
              new Operation(AGENTS_READ, "Read agent model selections", ManagementOperations.Access.READ),
              new Operation(AGENTS_CHANGE, "Change agent model selections", ManagementOperations.Access.CHANGE));
      }
  }

  private final ManagementRequestAccess management;

  private final AgentRuntimeClient runtime;
  private final OntologyAgentAccess access;
  private final OntologyAgentModelSettings agents;
  private final RetrieverAccess retrieverAccess;

  public ModelSettingsController(AgentRuntimeClient runtime, OntologyAgentAccess access, OntologyAgentModelSettings agents, RetrieverAccess retrieverAccess,
      ManagementRequestAccess management) {
    this.runtime = runtime;
    this.access = access;
    this.agents = agents;
    this.retrieverAccess = retrieverAccess;
    this.management = management;
  }

  private String domain(HttpServletRequest request) {
    return access.authenticated(request).owner().domainId();
  }

  private JSONObject success(Object data) { return JSONObject.of("success", true, "data", data); }

  @ManagementEndpoint(value = READ, enforced = false)
  @GetMapping("/model-settings")
  @Owned
  public Object read() throws Exception {
    return success(readSettings(management.require(READ).getDomainId()));
  }

  private JSONObject readSettings(String domain) throws Exception {
    return runtime.json(domain, "model-settings", "/v1/models/settings", "GET", null, null);
  }

  @Bean
  WorkbenchPanelRead modelSettingsPanelFacts() {
    return new WorkbenchPanelRead("platform:ModelConnection", "settings", (subject, parameters) -> {
      management.require(subject, READ);
      return panelSettings(subject.identity().domainId());
    });
  }

  @Bean
  WorkbenchPanelRead modelConnectionPanelList(ModelLibraryPanelReads panel) {
    return modelLibraryPanelRead("platform:ModelConnection", "list",
        (key, settings, language) -> panel.connections(settings, language));
  }

  @Bean
  WorkbenchPanelRead modelConnectionPanelRecord(ModelLibraryPanelReads panel) {
    return modelLibraryPanelRead("platform:ModelConnection", "record", panel::connection);
  }

  @Bean
  WorkbenchPanelRead modelConnectionPanelModels(ModelLibraryPanelReads panel) {
    return modelLibraryPanelRead("platform:ModelConnection", "models", panel::connectionModels);
  }

  @Bean
  WorkbenchPanelRead modelEntryPanelRecord(ModelLibraryPanelReads panel) {
    return modelLibraryPanelRead("platform:ModelEntry", "record", panel::model);
  }

  private WorkbenchPanelRead modelLibraryPanelRead(String type, String name, ModelLibraryRead reader) {
    return new WorkbenchPanelRead(type, name, (subject, parameters) -> {
      management.require(subject, READ);
      return reader.read((String) parameters.get("primaryKey"), panelSettings(subject.identity().domainId()),
          LocaleContextHolder.getLocale().toLanguageTag());
    });
  }

  @FunctionalInterface
  private interface ModelLibraryRead {
    Object read(String key, JSONObject settings, String language);
  }

  private JSONObject panelSettings(String domain) {
    return panelRuntimeFacts(() -> readSettings(domain));
  }

  private static <T> T panelRuntimeFacts(Callable<T> readFacts) {
    try {
      return readFacts.call();
    } catch (Exception failure) {
      if (failure instanceof InterruptedException) Thread.currentThread().interrupt();
      throw new CompletionException(failure);
    }
  }

  @org.springframework.beans.factory.annotation.Autowired
  private io.ontomato.dataengine.service.vector.VectorRebuildService vectors;

  @Bean
  WorkbenchPanelRead modelSettingsDescribe() {
    return new WorkbenchPanelRead("platform:ModelConnection", "describe", (subject, parameters) -> {
      management.require(subject, TEST);
      return panelRuntimeFacts(() -> runtime.json(subject.identity().domainId(), "model-describe",
          "/v1/models/describe", "POST", parameters, null));
    });
  }

  @ManagementEndpoint(value = DISCOVER, enforced = false)
  @PostMapping("/model-settings/discover")
  @Owned
  public Object discover(@RequestBody JSONObject body) throws Exception {
    return success(runtime.json(management.require(DISCOVER).getDomainId(), "model-discovery", "/v1/models/discover", "POST", body, null));
  }

  @ManagementEndpoint(value = CHANGE, enforced = false)
  @PostMapping("/model-settings/save")
  @Owned
  public Object save(@RequestBody JSONObject body) throws Exception {
    String domain = management.require(CHANGE).getDomainId();
    return success(saveSettings(domain, body));
  }
  private JSONObject saveSettings(String domain, JSONObject body) throws Exception {
    return vectors.saveModelSettings(domain,
        () -> runtime.json(domain, "model-settings", "/v1/models/settings", "PUT", body, null));
  }

  @GetMapping("/model-options")
  public Object options(HttpServletRequest request) throws Exception {
    return success(readModelOptions(domain(request)));
  }

  private JSONObject readModelOptions(String domain) throws Exception {
    return runtime.json(domain, "model-options", "/v1/models/options", "GET", null, null);
  }

  @ManagementEndpoint(value = TEST, enforced = false)
  @PostMapping("/model-settings/test")
  @Owned
  public DeferredResult<Object> test(@RequestBody JSONObject body) {
    return testModel(body, this::success, this::failure);
  }

  private DeferredResult<Object> testModel(JSONObject body, Function<JSONObject, ?> ok, Function<Throwable, ?> refuse) {
    var upstream = runtime.testModel(management.require(TEST).getDomainId(), body);
    var result = new DeferredResult<Object>(0L);
    result.onCompletion(() -> upstream.cancel(true));
    result.onError(error -> upstream.cancel(true));
    upstream.whenComplete((value, error) -> {
      if (error == null) result.setResult(ok.apply(value));
      else result.setResult(refuse.apply(error));
    });
    return result;
  }

  @ManagementEndpoint(value = AGENTS_READ, enforced = false)
  @GetMapping("/ontology/ai/agent-models")
  @Owned
  public Object agents(HttpServletRequest request) {
    management.require(AGENTS_READ);
    var caller = access.authenticated(request).owner();
    return success(readAgentModels(retrieverAccess.subject(caller)));
  }

  private JSONObject readAgentModels(SubjectContext subject) {
    boolean retrieverVisible = retrieverAccess.decide(subject, Verb.VIEW).allowed();
    return agents.list(subject.identity().domainId(), retrieverVisible);
  }

  @Bean
  WorkbenchPanelRead modelConnectionUsages(ModelUsagePanelReads panel) {
    return new WorkbenchPanelRead("platform:ModelConnection", "usages", (subject, parameters) -> {
      management.require(subject, READ);
      management.require(subject, AGENTS_READ);
      return panel.connectionUsages((String) parameters.get("primaryKey"),
          panelSettings(subject.identity().domainId()), readAgentModels(subject),
          LocaleContextHolder.getLocale().toLanguageTag());
    });
  }

  @Bean
  WorkbenchPanelRead modelUsagePanelForm(ModelUsagePanelReads panel) {
    return new WorkbenchPanelRead("platform:ModelUsage", "form", (subject, parameters) -> {
      if (!"domain".equals(parameters.get("primaryKey"))) {
        throw new OwnerRefusal("NOT_FOUND", "Domain model usage not found");
      }
      management.require(subject, READ);
      management.require(subject, AGENTS_READ);
      String domain = subject.identity().domainId();
      return panel.form(panelSettings(domain), readAgentModels(subject),
          retrieverAccess.decide(subject, Verb.EDIT).allowed(),
          parameters.get("values"), LocaleContextHolder.getLocale().toLanguageTag());
    });
  }

  @Bean
  WorkbenchPanelRead agentDefinitionPanelCount() {
    // Workbench counts its own definitions. Java contributes the one definition it owns.
    return new WorkbenchPanelRead("platform:AgentDefinition", "count", (subject, parameters) ->
        retrieverAccess.decide(subject, Verb.VIEW).allowed() ? 1 : 0);
  }

  @Bean
  WorkbenchPanelRead agentDefinitionPanelList(ApplicationCatalog applications) {
    return new WorkbenchPanelRead("platform:AgentDefinition", "list", (subject, parameters) ->
        JSONObject.of("retriever", retrieverAccess.decide(subject, Verb.VIEW).allowed() ? readVisibleRetriever(subject) : null,
            "applicationNames", applications.catalogueApplicationNames(subject, LocaleContextHolder.getLocale())));
  }

  @Bean
  WorkbenchPanelRead agentDefinitionDelegationCandidates(ApplicationCatalog applications) {
    return new WorkbenchPanelRead("platform:AgentDefinition", "delegationCandidates", (subject, parameters) ->
        JSONObject.of("retriever", retrieverAccess.decide(subject, Verb.USE).allowed() ? readVisibleRetriever(subject) : null,
            "applicationNames", applications.catalogueApplicationNames(subject, LocaleContextHolder.getLocale())));
  }

  private JSONObject readVisibleRetriever(SubjectContext subject) {
    var model = agents.read(subject.identity().domainId(), OntologyAgentStore.RETRIEVER);
    model.put("editable", retrieverAccess.decide(subject, Verb.EDIT).allowed());
    return model;
  }

  @Bean
  WorkbenchPanelRead agentDefinitionPanelRecord(AuthorizationService authorization, AuthorizationPolicies policies,
      JdbcAuthorizationStore store, ApplicationCatalog applications) {
    return new WorkbenchPanelRead("platform:AgentDefinition", "record", (subject, parameters) -> {
      var definition = agentDefinitionFacts(subject, parameters);
      var target = definition.target();
      if (OntologyAgentStore.RETRIEVER.equals(target.id())) {
        retrieverAccess.require(subject, Verb.VIEW);
        var model = readVisibleRetriever(subject);
        var result = JSONObject.of("retriever", model);
        boolean canViewPermissions = model.getBooleanValue("editable") || policies.canReadPolicies(subject);
        result.put("canViewPermissions", canViewPermissions);
        if (canViewPermissions)
          result.put("shared", policies.domainUseGranted(target, store.domainPolicy(target.domainId()).policyId()));
        var applicationId = model.getString("applicationId");
        if (applicationId != null)
          result.put("applicationName", applications.catalogueApplicationName(applicationId, subject, LocaleContextHolder.getLocale()));
        return result;
      }
      var applicationId = parameters.get("applicationId");
      if (parameters.containsKey("applicationId") && (!(applicationId instanceof String id) || id.isBlank()))
        throw AgentHttpException.invalid("Invalid agent definition application ID");
      boolean editable = agentDefinitionEditable(authorization, subject, definition);
      boolean canViewPermissions = editable || policies.canReadPolicies(subject);
      var result = JSONObject.of("editable", editable, "canViewPermissions", canViewPermissions);
      if (canViewPermissions)
        result.put("shared", policies.domainUseGranted(target, store.domainPolicy(target.domainId()).policyId()));
      if (applicationId != null)
        result.put("applicationName", applications.catalogueApplicationName((String) applicationId, subject, LocaleContextHolder.getLocale()));
      return result;
    });
  }

  @Bean
  WorkbenchPanelRead agentDefinitionPanelForm(AuthorizationService authorization, AgentExecutionSettings execution,
      ChatModelChoices choices, OntologyAgentDefinitions definitions) {
    return new WorkbenchPanelRead("platform:AgentDefinition", "form", (subject, parameters) -> {
      var definition = agentDefinitionFacts(subject, parameters);
      if (OntologyAgentStore.RETRIEVER.equals(definition.target().id())) {
        retrieverAccess.require(subject, Verb.VIEW);
        var retriever = readVisibleRetriever(subject);
        var held = parameters.containsKey("modelSelection") ? formSelection(parameters.get("modelSelection"), "modelSelection")
            : retriever.getJSONObject("modelSelection");
        return JSONObject.of("retriever", retriever, "modelChoices", modelChoices(choices, subject, held),
            "definition", definitions.retrieverDefinition(LocaleContextHolder.getLocale().toLanguageTag()));
      }
      var facts = JSONObject.of("editable", agentDefinitionEditable(authorization, subject, definition),
          "canSetExecutionUser", subject.roles().administrator(),
          "modelChoices", modelChoices(choices, subject, formSelection(parameters.get("modelSelection"), "modelSelection")));
      addAgentFormValidation(facts, subject, parameters, execution);
      return facts;
    });
  }

  @Bean
  WorkbenchPanelRead agentDefinitionPanelCreateForm(AuthorizationService authorization, AuthorizationPolicies policies,
      AgentExecutionSettings execution, ChatModelChoices choices) {
    return new WorkbenchPanelRead("platform:AgentDefinition", "createForm", (subject, parameters) -> {
      var create = authorization.decide(subject, ObjectSave.request(Kind.AGENT));
      if (!create.allowed()) throw new AgentHttpException(403, create.code(), create.reason());
      var copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
      var facts = JSONObject.of("canSetExecutionUser", subject.roles().administrator(),
          "modelChoices", modelChoices(choices, subject, formSelection(parameters.get("modelSelection"), "modelSelection")),
          "firstPublicationOptions", policies.firstPublicationOptions(subject, copy));
      addAgentFormValidation(facts, subject, parameters, execution);
      return facts;
    });
  }

  /** The model choices alone, for the workbench's own agent definition form, which judges the reader by itself. */
  @Bean
  WorkbenchPanelRead agentDefinitionModelChoices(ChatModelChoices choices) {
    return new WorkbenchPanelRead("platform:AgentDefinition", "modelChoices", (subject, parameters) ->
        modelChoices(choices, subject, formSelection(parameters.get("modelSelection"), "modelSelection")));
  }

  /** The model and reasoning level choices an agent definition form offers for the selection it holds. */
  private JSONObject modelChoices(ChatModelChoices choices, SubjectContext subject, JSONObject held) {
    var library = ChatModelChoices.Library.fromOptions(panelRuntimeFacts(() -> readModelOptions(subject.identity().domainId())));
    var offered = choices.choices(library, true, held, LocaleContextHolder.getLocale().toLanguageTag());
    var result = JSONObject.of("options", offered.options());
    if (offered.warning() != null) result.put("warning", offered.warning());
    return result;
  }

  /** A model selection the workbench passes for an agent form: a model name or null, and an optional level. */
  private static JSONObject formSelection(Object value, String name) {
    if (!(value instanceof Map<?, ?> fields) || !(fields.get("modelId") == null || fields.get("modelId") instanceof String)
        || fields.containsKey("reasoningLevel") && !(fields.get("reasoningLevel") instanceof String))
      throw AgentHttpException.invalid("Invalid agent form " + name);
    return JSONObject.from(fields);
  }

  private void addAgentFormValidation(JSONObject facts, SubjectContext subject, Map<String, Object> parameters, AgentExecutionSettings execution) {
    if (!parameters.containsKey("validation")) return;
    if (!(parameters.get("validation") instanceof Map<?, ?> validation))
      throw AgentHttpException.invalid("Invalid agent form validation");
    String previous = nullableFormValue(validation, "oldExecutionUserId");
    String selected = nullableFormValue(validation, "executionUserId");
    var selection = formSelection(validation.get("modelSelection"), "validation: modelSelection");
    String modelId = selection.getString("modelId");
    String level = selection.getString("reasoningLevel");
    try {
      execution.validate(subject, previous, selected);
    } catch (AgentHttpException refusal) {
      if (refusal.status() != 400 && refusal.status() != 403) throw refusal;
      facts.put("executionError", refusal.getMessage());
      return;
    }
    if (modelId != null || level != null) {
      var checked = panelRuntimeFacts(() -> runtime.checkChatModelSelection(subject.identity().domainId(), modelId, level));
      facts.put("modelAllowed", checked.modelAllowed());
      facts.put("reasoningAllowed", checked.reasoningAllowed());
    }
  }

  private static String nullableFormValue(Map<?, ?> validation, String key) {
    var value = validation.get(key);
    if (!validation.containsKey(key) || value != null && !(value instanceof String))
      throw AgentHttpException.invalid("Invalid agent form validation: " + key);
    return (String) value;
  }

  private static boolean agentDefinitionEditable(AuthorizationService authorization, SubjectContext subject,
      AgentDefinitionFacts definition) {
    var target = definition.target();
    var facts = definition.ownerFacts();
    var view = authorization.decide(subject, new ObjectAccess(target, Verb.VIEW, facts));
    if (!view.allowed()) throw new AgentHttpException(403, view.code(), view.reason());
    return authorization.decide(subject, new ObjectAccess(target, Verb.EDIT, facts)).allowed();
  }

  @Bean
  WorkbenchPanelRead agentDefinitionDeleteAvailability(AuthorizationService authorization) {
    return new WorkbenchPanelRead("platform:AgentDefinition", "deleteAvailability", (subject, parameters) -> {
      var definition = agentDefinitionFacts(subject, parameters);
      var facts = definition.ownerFacts();
      if (facts.ownerId() != null && facts.ownerId().isBlank())
        throw AgentHttpException.invalid("Invalid object owner facts.");
      return authorization.decide(subject, new ObjectAccess(definition.target(), Verb.EDIT, facts)).allowed();
    });
  }

  private record AgentDefinitionFacts(ObjectTarget target, OwnerFacts ownerFacts) {}

  private static AgentDefinitionFacts agentDefinitionFacts(SubjectContext subject, Map<String, Object> parameters) {
    if (!(parameters.get("primaryKey") instanceof String id) || id.isBlank())
      throw AgentHttpException.invalid("An agent definition ID is required");
    var target = new ObjectTarget(subject.identity().domainId(), Kind.AGENT, id);
    if (OntologyAgentStore.RETRIEVER.equals(id))
      return new AgentDefinitionFacts(target, new OwnerFacts(null, DefinitionState.PUBLISHED));
    var ownerId = parameters.get("ownerId");
    if (!parameters.containsKey("ownerId") || ownerId != null && !(ownerId instanceof String))
      throw AgentHttpException.invalid("The agent definition owner is required");
    return new AgentDefinitionFacts(target, new OwnerFacts((String) ownerId, DefinitionState.PUBLISHED));
  }

  @ManagementEndpoint(value = AGENTS_READ, enforced = false)
  @GetMapping("/ontology/ai/agent-models/{id}")
  @Owned
  public Object agent(@PathVariable String id, HttpServletRequest request) {
    if (!OntologyAgentStore.RETRIEVER.equals(id))
      return success(agents.read(management.require(AGENTS_READ).getDomainId(), id));
    var owner = access.authenticated(request).owner();
    var subject = retrieverAccess.subject(owner);
    retrieverAccess.require(subject, Verb.VIEW);
    return success(readVisibleRetriever(subject));
  }

  @ManagementEndpoint(value = AGENTS_CHANGE, enforced = false)
  @PutMapping("/ontology/ai/agent-models/{id}")
  @Owned
  public Object agent(@PathVariable String id, @RequestBody JSONObject body, HttpServletRequest request) throws Exception {
    if (!OntologyAgentStore.RETRIEVER.equals(id))
      return success(agents.save(management.require(AGENTS_CHANGE).getDomainId(), id, body));
    var owner = access.authenticated(request).owner();
    retrieverAccess.require(retrieverAccess.subject(owner), Verb.EDIT);
    return success(agents.save(owner.domainId(), id, body));
  }

  public static List<io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration> panelOperationDeclarations() {
    return ModelSettingsPanelOperations.declarations();
  }

  @PostMapping(WRITE)
  public JSONObject panelSettingsWrite(@PathVariable String operation, @RequestBody Call call,
      HttpServletRequest request) throws Exception {
    if (call.target() == null) throw AgentHttpException.invalid("A model settings target is required");
    String domain = management.require(READ).getDomainId();
    var settings = readSettings(domain);
    if ((operation.startsWith("save-") || "add-model".equals(operation)) && call.input() == null)
      throw AgentHttpException.invalid("A model settings form submission is required");
    try {
      return switch (operation) {
        case "save-connection" -> saveConnection(call, settings);
        case "delete-connection" -> deleteConnection(call.target().selected(CONNECTION), settings);
        case "add-model", "save-model" -> saveModel(call, settings, "add-model".equals(operation));
        case "delete-model" -> deleteModel(call.target().selected(ENTRY), settings);
        case "save-usage" -> saveUsage(call, settings, domain, request);
        default -> throw new IllegalStateException(operation);
      };
    } catch (AgentHttpException refusal) {
      if (refusal.status() < 400 || refusal.status() >= 500 || refusal.status() == 401 || refusal.status() == 403) throw refusal;
      return of("kind", "refusal", "code", refusal.code(), "message", refusal.getMessage());
    }
  }

  private JSONObject saveConnection(Call call, JSONObject settings) throws Exception {
    String name = call.target().draft() ? null : connectionKey(call.target());
    if (name != null) requireRecord(settings, "connections", name, "Connection");
    var draft = connection(call.input(), settings, name);
    if (!draft.errors().isEmpty()) return refusal("INVALID_CONNECTION", draft.errors());
    var next = settingsWrite(settings);
    next.getJSONObject("connections").put(draft.name(), draft.value());
    return saveLibrary(next, of("id", draft.name()));
  }

  private JSONObject deleteConnection(String name, JSONObject settings) throws Exception {
    requireRecord(settings, "connections", name, "Connection");
    var next = settingsWrite(settings);
    next.getJSONObject("connections").remove(name);
    var removed = connectionModels(settings, name);
    removed.forEach(next.getJSONObject("models")::remove);
    clearDefaults(next, removed);
    return saveLibrary(next, of());
  }

  private JSONObject saveModel(Call call, JSONObject settings, boolean creating) throws Exception {
    String current = creating ? null : call.target().selected(ENTRY);
    String connection = creating ? connectionKey(call.target())
        : requireRecord(settings, "models", current, "Model").getString("connection");
    requireRecord(settings, "connections", connection, "Connection");
    var draft = model(call.input(), settings, connection, current);
    if (!draft.errors().isEmpty()) return refusal("INVALID_MODEL", draft.errors());
    var entry = draft.value();
    if (entry.containsKey("overrides")) {
      String domain = management.require(TEST).getDomainId();
      var describe = runtime.json(domain, "model-describe", "/v1/models/describe", "POST",
          of("target", of("kind", creating ? "connection" : "model", "name", creating ? connection : current),
              "model", entry), null);
      removeDirectoryOverrides(entry, describe.getJSONObject("description"), creating ? null : call.input().submittedFields());
    }
    var next = settingsWrite(settings);
    var models = next.getJSONObject("models");
    if (!creating && !current.equals(draft.name())) {
      models.remove(current);
      for (String field : List.of("defaultModel", "embeddingModel")) {
        if (current.equals(next.getString(field))) next.put(field, draft.name());
      }
    }
    models.put(draft.name(), entry);
    for (var field : Map.of("defaultModel", "chat", "embeddingModel", "embedding").entrySet()) {
      String selected = next.getString(field.getKey());
      if (selected != null && !field.getValue().equals(models.getJSONObject(selected).getString("type")))
        next.put(field.getKey(), null);
    }
    return saveLibrary(next, of("id", draft.name(), "connection", connection));
  }

  private JSONObject deleteModel(String name, JSONObject settings) throws Exception {
    var entry = requireRecord(settings, "models", name, "Model");
    var next = settingsWrite(settings);
    next.getJSONObject("models").remove(name);
    clearDefaults(next, Set.of(name));
    return saveLibrary(next, of("connection", entry.getString("connection")));
  }

  private JSONObject saveLibrary(JSONObject next, JSONObject result) throws Exception {
    saveSettings(management.require(CHANGE).getDomainId(), next);
    return of("kind", "success", "data", result);
  }

  private JSONObject saveUsage(Call call, JSONObject settings, String domain, HttpServletRequest request) throws Exception {
    requireUsage(call.target());
    var listed = panelAgents(request);
    var change = ModelSettingsUsageChange.prepare(settings, listed, call.input());
    var errors = new ArrayList<>(change.errors());
    var explicit = change.tasks().stream().map(task -> task.selection().getString("modelId"))
        .filter(Objects::nonNull).distinct().toList();
    if (!explicit.isEmpty()) {
      var checks = runtime.checkChatModelSelections(domain, explicit.stream()
          .map(model -> new AgentRuntimeClient.ChatModelSelection(model, null)).toList());
      for (var task : change.tasks()) {
        String model = task.selection().getString("modelId");
        if (model != null && !checks.get(explicit.indexOf(model)).modelAllowed())
          errors.add(field(task.path(), "invalid_option", COPY + "usage.missingWarning",
              "name", task.selection().getString("modelId")));
      }
    }
    if (!errors.isEmpty()) return refusal("INVALID_MODEL_USAGE", errors);
    var savedFields = new JSONObject();
    if (change.defaultsChanged(settings)) {
      settings = saveSettings(management.require(CHANGE).getDomainId(), change.next());
      change.acknowledgeDefaults(savedFields, settings);
    }
    var updated = new ArrayList<>(listed);
    for (var task : change.tasks()) {
      try {
        String id = task.agent().getString("id");
        var response = (JSONObject) agent(id, of("modelSelection", task.selection()), request);
        var saved = response.getJSONObject("data");
        updated.set(updated.indexOf(task.agent()), saved);
        savedFields.put(task.path(), saved.getJSONObject("modelSelection"));
      } catch (ResponseStatusException refused) {
        if (savedFields.isEmpty() || !refused.getStatusCode().is4xxClientError()) throw refused;
        return partialUsage(HttpStatus.valueOf(refused.getStatusCode().value()).name(), refused.getReason(), task.path(), savedFields);
      } catch (AgentHttpException refused) {
        if (refused.status() < 400 || refused.status() >= 500) throw refused;
        if (savedFields.isEmpty() && (refused.status() == 401 || refused.status() == 403)) throw refused;
        return partialUsage(refused.code(), refused.getMessage(), task.path(), savedFields);
      }
    }
    return of("kind", "success", "data", ModelUsagePanelReads.values(settings, updated, null));
  }

  private JSONObject partialUsage(String code, String message, String path, JSONObject saved) {
    if (!saved.isEmpty()) {
      var language = LocaleContextHolder.getLocale().toLanguageTag();
      var labels = saved.keySet().stream().map(field -> modelUsagePanel.selectionLabel(field, language)).toList();
      message = text(COPY + "usage.partialSave", "saved", String.join(text(COPY + "usage.savedLabelSeparator"), labels),
          "failed", modelUsagePanel.selectionLabel(path, language), "reason", message);
    }
    var receipt = of("kind", "refusal", "code", code, "message", message,
        "errors", List.of(of("field", path, "code", "invalid_option", "message", message)));
    if (!saved.isEmpty()) receipt.put("savedFields", saved);
    return receipt;
  }

  @org.springframework.beans.factory.annotation.Autowired
  private ModelUsagePanelReads modelUsagePanel;

  @PostMapping(IMPACT)
  public JSONObject panelSettingsImpact(@PathVariable String operation, @RequestBody Calls batch,
      HttpServletRequest request) throws Exception {
    var call = batch.single();
    if (call.target() == null) throw AgentHttpException.invalid("A model settings target is required");
    if (operation.startsWith("save-") && call.input() == null)
      throw AgentHttpException.invalid("A model settings form submission is required");
    var settings = readSettings(management.require(READ).getDomainId());
    var notes = new ArrayList<String>();
    String type;
    String key;
    switch (operation) {
      case "delete-connection" -> {
        type = CONNECTION;
        key = connectionKey(call.target());
        var removed = connectionModels(settings, key);
        notes.add(impactText("deleteConnection", "name", key));
        if (!removed.isEmpty()) notes.add(impactText("connectionModels", "count", removed.size()));
        addClearNotes(notes, settings, removed);
        var names = agentReferences(panelAgents(request), removed, modelUsagePanel);
        if (!names.isEmpty()) notes.add(impactText("affectedAgents", "names", names));
      }
      case "delete-model" -> {
        type = ENTRY;
        key = call.target().selected(type);
        notes.add(impactText("deleteModel", "name", key));
        addClearNotes(notes, settings, Set.of(key));
        var names = agentReferences(panelAgents(request), Set.of(key), modelUsagePanel);
        if (!names.isEmpty()) notes.add(impactText("affectedAgents", "names", names));
      }
      case "save-model" -> {
        type = ENTRY;
        key = call.target().selected(type);
        var listed = panelAgents(request);
        var existing = settings.getJSONObject("models").getJSONObject(key);
        if (existing == null) return success(null);
        var draft = model(call.input(), settings, existing.getString("connection"), key);
        if (!draft.errors().isEmpty()) return success(null);
        var next = draft.value();
        if (!"chat".equals(next.getString("type")) && key.equals(settings.getString("defaultModel")))
          notes.add(impactText("clearsDefaultChat", "name", key));
        if (key.equals(settings.getString("embeddingModel"))) {
          if (!"embedding".equals(next.getString("type"))) notes.add(impactText("clearsEmbedding", "name", key));
          else if (!Objects.equals(next.getInteger("dimensions"), existing.getInteger("dimensions")))
            notes.add(impactText("embeddingDimensionsChanged"));
        }
        if (!key.equals(draft.name())) {
          var names = agentReferences(listed, Set.of(key), modelUsagePanel);
          if (!names.isEmpty()) notes.add(impactText("renameAffectsAgents", "from", key, "to", draft.name(), "names", names));
        }
      }
      case "save-usage" -> {
        type = USAGE;
        key = requireUsage(call.target());
        var change = ModelSettingsUsageChange.prepare(settings, List.of(), call.input());
        if (!change.errors().isEmpty()) return success(null);
        var nextDefault = change.next().getString("defaultModel");
        var nextEmbedding = change.next().getString("embeddingModel");
        if (!Objects.equals(nextDefault, settings.getString("defaultModel"))) {
          notes.add(nextDefault == null ? impactText("clearDefaultChat") : impactText("changeDefaultChat", "name", nextDefault));
        }
        if (!Objects.equals(nextEmbedding, settings.getString("embeddingModel"))) {
          notes.add(nextEmbedding == null ? impactText("embeddingClear")
              : impactText(settings.getString("embeddingModel") == null ? "embeddingSet" : "embeddingChange", "name", nextEmbedding));
        }
      }
      default -> throw new IllegalStateException(operation);
    }
    if (notes.isEmpty()) return success(null);
    String label = USAGE.equals(type) ? ModelSettingsPanelCopy.usageTitle(LocaleContextHolder.getLocale()) : key;
    return success(of("summary", String.join(" ", notes), "total", 1,
        "objects", List.of(of("target", of("objectType", type, "primaryKey", key), "label", label))));
  }

  @PostMapping(PATH + "/label")
  public JSONObject panelSettingsLabel(@RequestBody Map<String, String> input) {
    return success(of("label", input.get("id")));
  }

  @PostMapping(DISCOVER_PATH)
  public JSONObject panelDiscover(@RequestBody JSONObject input) throws Exception {
    String domain = management.require(READ).getDomainId();
    var settings = readSettings(domain);
    var body = connectionRequest(input.getJSONObject("draft"), settings);
    return of("kind", "success", "data", readResult(runtime.json(management.require(DISCOVER).getDomainId(),
        "model-discovery", "/v1/models/discover", "POST", body, null)));
  }

  @PostMapping(TEST_PATH)
  public DeferredResult<Object> panelTest(@RequestBody JSONObject input) throws Exception {
    var settings = readSettings(management.require(READ).getDomainId());
    boolean draft = input.containsKey("draft");
    var parameters = draft ? input.getJSONObject("parameters") : input;
    if (parameters == null) throw AgentHttpException.invalid("Model parameters are required");
    String model = name(parameters.get("modelName"));
    if (model == null) throw AgentHttpException.invalid("A model name is required");
    var body = draft ? connectionRequest(input.getJSONObject("draft"), settings) : new JSONObject();
    var entry = new JSONObject(requireRecord(settings, "models", model, "Model"));
    if (!draft) {
      String connection = entry.getString("connection");
      body.put("connectionName", connection);
      body.put("connection", requireRecord(settings, "connections", connection, "Connection"));
    }
    entry.put("connection", body.getString("connectionName"));
    String prompt = str(parameters.get("prompt"));
    body.put("prompt", prompt == null || prompt.isBlank() ? "Hello" : prompt);
    body.put("model", entry);
    return testModel(body, value -> of("kind", "success", "data", readResult(value)), this::panelReadFailure);
  }

  private static JSONObject connectionRequest(JSONObject draft, JSONObject settings) {
    if (draft == null || !validConnectionName(str(draft.get("name"))))
      throw AgentHttpException.invalid(text(COPY + "errors.connectionNameFormat"));
    String name = draft.getString("name");
    var saved = settings.getJSONObject("connections").getJSONObject(name);
    var errors = new ArrayList<JSONObject>();
    var connection = connectionValues(draft, saved == null ? null : saved.getString("apiKey"), settings, errors);
    if (!errors.isEmpty()) throw AgentHttpException.invalid(errors.getFirst().getString("message"));
    return of("connectionName", name, "connection", connection, "prompt", "Hello");
  }

  private static JSONObject readResult(JSONObject value) {
    return of("kind", "json", "value", value);
  }

  private List<JSONObject> panelAgents(HttpServletRequest request) {
    return ((JSONObject) agents(request)).getJSONObject("data").getJSONArray("agents").stream()
        .map(JSONObject.class::cast).toList();
  }

  private static String connectionKey(Target target) {
    String key = target.selected(CONNECTION);
    if (!validConnectionName(key)) throw AgentHttpException.invalid(text(COPY + "errors.connectionNameFormat"));
    return key;
  }

  private static String requireUsage(Target target) {
    String key = target.selected(USAGE);
    if (!"domain".equals(key)) throw new AgentHttpException(404, "NOT_FOUND", "Domain model usage not found");
    return key;
  }

  private static JSONObject requireRecord(JSONObject settings, String catalogue, String name, String label) {
    var record = settings.getJSONObject(catalogue).getJSONObject(name);
    if (record == null) throw new AgentHttpException(404, "NOT_FOUND", label + " '" + name + "' not found");
    return record;
  }

  private static Set<String> connectionModels(JSONObject settings, String connection) {
    var models = settings.getJSONObject("models");
    var keys = new LinkedHashSet<String>();
    for (String key : models.keySet()) {
      if (connection.equals(models.getJSONObject(key).getString("connection"))) keys.add(key);
    }
    return keys;
  }

  private static void clearDefaults(JSONObject next, Set<String> removed) {
    for (String field : List.of("defaultModel", "embeddingModel")) {
      var model = next.getString(field);
      if (model != null && removed.contains(model)) next.put(field, null);
    }
  }

  private static void addClearNotes(List<String> notes, JSONObject settings, Set<String> removed) {
    var chat = settings.getString("defaultModel");
    var embedding = settings.getString("embeddingModel");
    if (chat != null && removed.contains(chat)) notes.add(impactText("clearsDefaultChat", "name", chat));
    if (embedding != null && removed.contains(embedding)) notes.add(impactText("clearsEmbedding", "name", embedding));
  }

  private static String agentReferences(List<JSONObject> listed, Set<String> models, ModelUsagePanelReads panel) {
    var language = LocaleContextHolder.getLocale().toLanguageTag();
    return listed.stream().filter(agent -> {
      var model = agent.getJSONObject("modelSelection").getString("modelId");
      return model != null && models.contains(model);
    }).map(agent -> panel.agentLabel(agent.getString("kind"), language)).collect(java.util.stream.Collectors.joining(", "));
  }

  private static String impactText(String key, Object... parameters) {
    return text(COPY + "impact." + key, parameters);
  }

  @ExceptionHandler(Exception.class)
  public ResponseEntity<Object> requestFailure(Exception error, HttpServletRequest request) {
    var mapping = request.getAttribute(org.springframework.web.servlet.HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE);
    return DISCOVER_PATH.equals(mapping) || TEST_PATH.equals(mapping) ? panelReadFailure(error) : failure(error);
  }

  public ResponseEntity<Object> failure(Exception error) { return failure((Throwable) error); }

  private ResponseEntity<Object> panelReadFailure(Throwable error) {
    var reply = failure(error);
    int code = reply.getStatusCode().value();
    if (code == 401 || code == 403) return reply;
    var body = (JSONObject) reply.getBody();
    var status = reply.getStatusCode().is2xxSuccessful() ? HttpStatus.UNPROCESSABLE_ENTITY : reply.getStatusCode();
    String kind = status.is5xxServerError() ? "failure" : "refusal";
    String errorCode = body.getString("code");
    String message = body.getString("message");
    return ResponseEntity.status(status).body(of("kind", kind,
        "code", errorCode != null && !errorCode.isBlank() ? errorCode : "MODEL_READ_FAILED",
        "message", message != null ? message : "Model request failed"));
  }

  private ResponseEntity<Object> failure(Throwable error) {
    while (error instanceof java.util.concurrent.CompletionException && error.getCause() != null) error = error.getCause();
    int status = 503;
    String code = "DEPENDENCY_UNAVAILABLE", message = "Model configuration service is unavailable";
    if (error instanceof org.springframework.http.converter.HttpMessageNotReadableException) {
      status = 400; code = "INVALID_REQUEST"; message = "Expected a JSON object";
    }
    if (error instanceof AgentHttpException known) {
      status = known.status(); code = known.code(); message = known.getMessage();
    } else if (error instanceof ResponseStatusException refusal) {
      status = refusal.getStatusCode().value();
      code = status == 401 ? "UNAUTHENTICATED" : HttpStatus.valueOf(status).name();
      message = refusal.getReason();
    } else if (status == 503) {
      // The generic answer hides the cause from the caller; keep it in the service log.
      log.warn("Model configuration request failed", error);
    }
    return ResponseEntity.status(status).body(JSONObject.of("success", false, "code", code, "message", message));
  }
}
