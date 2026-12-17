package io.ontomato.dataengine.schedules;

import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;
import static io.ontomato.dataengine.service.authorization.CapabilityDefinitions.access;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.OntologyNeighborFacts.Name;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.time.Instant;
import java.time.ZoneId;
import java.util.Collection;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.function.Function;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import java.util.stream.StreamSupport;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
@RequiredArgsConstructor
public class PlatformTasks {
  public static final String CHANGE = "trigger.lifecycle.change";
  static final String AGENT_TARGET_KIND = "agent";
  static final String AGENT_APP_ID = "agents";

  @org.springframework.stereotype.Component
  static final class Operations implements ManagementOperations.Contributor {
    @Override public List<ManagementOperations.Operation> managementOperations() {
      return List.of(new ManagementOperations.Operation(CHANGE,
          "Publish triggers that run as another member or accept events without sign-in",
          ManagementOperations.Access.CHANGE));
    }
  }

  private final TaskStore store;
  private final SaTokenIdentityService identities;
  private final ScheduleIdentity identity;
  private final UserCredentials credentials;
  private final ScheduleApplications applications;
  private final TriggerCapabilities capabilities;
  private final CapabilityDefinitions definitions;
  private final TransactionTemplate transactions;

  @Autowired(required = false)
  private TriggerSourceSecrets sourceSecrets;

  @Autowired(required = false)
  private AuthorizationPolicies authorizationPolicies;

  @Value("${SCHEDULE_TIMEZONE:}")
  private String configuredZone;


  /** A refusal text localized at the HTTP boundary; {limit} is replaced by the limit. */
  record LocalizedMessage(String key, int limit) {
    String in(io.ontomato.dataengine.service.LangService language, String locale) {
      return language.get(locale, key).replace("{limit}", String.valueOf(limit));
    }
  }

  public record Created(JsonNode task, boolean created) {}
  private record Prepared(TaskDefinition definition, JsonNode summary) {}

  private User current() {
    var user = identities.getCurrentUser();
    if (user == null || user.getId() == null || user.getDomainId() == null || !user.isEnable())
      throw new ScheduleException(401, "UNAUTHENTICATED", "A current domain user is required");
    identities.getCurrentCredentialExpiresAt();
    return user;
  }

  private String zone() {
    return configuredZone.isBlank() ? ZoneId.systemDefault().getId() : configuredZone;
  }

  private ScheduleApplication.Actor onlineActor(User user, String locale) {
    return new ScheduleApplication.Actor(user, identity.dataPermission(user.getDomainId(), user.getId()),
        identity.onlineToken(), identity.onlineApiKey(), locale);
  }

  private ScheduleApplication.Actor backgroundActor(User user, String key, String locale) {
    return new ScheduleApplication.Actor(user, identity.dataPermission(user.getDomainId(), user.getId()), null, key, locale);
  }

  private User executor(User actor, String id) {
    if (actor.getId().equals(id)) return actor;
    var user = identity.creator(actor.getDomainId(), id);
    if (user == null || !user.isEnable())
      throw new ScheduleException(422, "TARGET_UNAVAILABLE", "The executor is not an active member of this domain");
    return user;
  }

  private static ScheduleException missing() {
    return new ScheduleException(404, "TASK_NOT_FOUND", "Trigger or run not found");
  }

  private Trigger accessible(String id, User user, Verb verb, boolean lock) {
    return accessible(id, definitions.subject(user), verb, lock);
  }

  private Trigger accessible(String id, SubjectContext subject, Verb verb, boolean lock) {
    var task = store.get(id, lock);
    if (task == null || !task.domain().equals(subject.identity().domainId())) throw missing();
    if (!canRead(subject, task)) throw missing();
    if (verb != Verb.USE) definitions.require(subject, access(task, verb));
    return task;
  }

  private static long revision(JsonNode value) {
    return revision(value, "Invalid revision");
  }

  static long revision(JsonNode value, String message) {
    var revision = value.path("revision");
    if (!revision.isIntegralNumber() || !revision.canConvertToLong() || revision.asLong() < 1
        || revision.asLong() > 9007199254740991L) throw bad(message);
    return revision.asLong();
  }

  private static void checkRevision(Trigger task, long expected) {
    if (task.revision() != expected)
      throw new ScheduleException(409, "REVISION_CONFLICT", "The trigger changed; reload before editing");
  }

  private void requireIdle(String task) {
    UUID active = store.active(task);
    if (active != null)
      throw new ScheduleException(409, "TASK_RUNNING", "Trigger is already running", Map.of("activeRunId", active));
  }

  private void requireCapacity(TaskDefinition definition, String domain, String creator) {
    if (!definition.application()) return;
    int limit = applications.require(definition.appId(), domain).creatorLimit();
    if (limit > 0 && store.creatorCount(domain, creator, definition.appId()) >= limit)
      throw new ScheduleException(409, "TASK_LIMIT_REACHED", "Application trigger limit reached");
  }

  private static boolean priority(Trigger task, Function<String, String> lastRunStatus) {
    return task.pause() != null || "failed".equals(lastRunStatus.apply(task.id()));
  }

  private static Comparator<Trigger> listOrder(Function<String, String> lastRunStatus) {
    return Comparator.<Trigger, Boolean>comparing(task -> priority(task, lastRunStatus)).reversed()
        .thenComparing(task -> priority(task, lastRunStatus) ? Instant.MAX : task.nextRunAt(),
            Comparator.nullsLast(Comparator.naturalOrder()))
        .thenComparing(Trigger::updatedAt, Comparator.reverseOrder()).thenComparing(Trigger::id);
  }

  private List<JsonNode> views(List<Trigger> tasks, String domainId, String member) {
    var names = capabilities.names(domainId, tasks);
    var runs = runViews(tasks, member);
    return orderedTasks(tasks, runs).map(task -> view(task, runs.get(task.id()), names, member)).toList();
  }

  private Map<String, TaskStore.RunViews> runViews(List<Trigger> tasks, String member) {
    return store.runViews(tasks.stream().map(Trigger::id).toList(), member).stream()
        .collect(Collectors.toMap(TaskStore.RunViews::id, Function.identity()));
  }

  private static Stream<Trigger> orderedTasks(List<Trigger> tasks, Map<String, TaskStore.RunViews> runs) {
    return tasks.stream().filter(task -> runs.containsKey(task.id())).sorted(listOrder(id -> {
      var lastRun = runs.get(id).lastRun();
      return lastRun == null ? null : lastRun.status();
    }));
  }

  private JsonNode view(Trigger task, User user) {
    return view(task, user.getId());
  }

  private JsonNode view(Trigger task, String member) {
    return views(List.of(task), task.domain(), member).stream().findFirst().orElseThrow(PlatformTasks::missing);
  }

  private JsonNode view(Trigger task, TaskStore.RunViews runs, TriggerCapabilities.Names names, String member) {
    var definition = task.definition();
    return object("id", task.id(), "creatorId", task.creator(), "executorId", task.executor(),
        "coauthorIds", task.coauthors(), "reviewedBy", task.reviewer(), "status", task.status(), "version", task.version(),
        "title", definition.title(), "description", definition.description(), "targetKind", definition.targetKind(),
        "targetId", definition.targetId(),
        "triggerSource", definition.content().path("source"),
        "triggerActivation", definition.content().path("activation"),
        "targetName", names.forTarget(definition), "appId", definition.appId(),
        "content", activationContent(definition), "formRevision", definition.formRevision(),
        "summary", definition.application() ? array() : task.summary(),
        "frequency", definition.frequency(), "timeZone", definition.timeZone(), "notifyEmail", definition.notifyEmail(),
        "enabled", task.enabled(), "pause", pauseView(task, member), "nextRunAt", task.nextRunAt(), "lastFiredAt", task.lastFiredAt(),
        "revision", task.revision(), "createdAt", task.createdAt(), "updatedAt", task.updatedAt(),
        "activeRunId", runs.active(), "lastRun", runs.lastRun() == null ? null : runs.lastRun().summaryView(member),
        "latestResult", runs.latestResult() == null ? null : object("runId", runs.latestResult(), "link", runs.link()),
        "ingressSecretConfigured", sourceSecrets != null && sourceSecrets.configured(task.id()));
  }

  /** The target-owned content is the activation's business fields; source and the identity fields stay in trigger facts. */
  private static ObjectNode activationContent(TaskDefinition definition) {
    if (definition.application()) return (ObjectNode) definition.applicationValues().deepCopy();
    var activation = (ObjectNode) definition.content().path("activation").deepCopy();
    activation.remove(List.of("kind", "id", "formRevision"));
    return activation;
  }

  private static TaskStore.Failure pauseView(Trigger task, String member) {
    return task.pause() == null || task.executor().equals(member) ? task.pause()
        : new TaskStore.Failure(task.pause().code(), "The trigger is paused");
  }

  public JsonNode list(String app, String kind, String status, boolean countOnly) {
    return list(definitions.subject(current()), app, kind, status, countOnly);
  }

  JsonNode list(SubjectContext subject, String app, String kind, String status, boolean countOnly) {
    if (app != null && !app.matches("[a-z][a-z0-9-]{0,63}")) throw bad("Invalid application ID");
    if (kind != null && !Set.of("action", "workflow", "application", "agentMailbox").contains(kind))
      throw bad("Invalid target kind");
    if (status != null && !Trigger.STATUSES.contains(status)) throw bad("Invalid status");
    var tasks = readable(subject, app, kind, status);
    if (countOnly) return object("total", tasks.size());
    var domain = subject.identity().domainId();
    var member = subject.identity().userId();
    return object("tasks", views(tasks, domain, member), "timeZone", zone());
  }

  record PanelRow(JsonNode task, TaskAttention attention) {}
  record TargetKindLabel(String key, String label) {}

  private record TaskAttention(boolean isRunning, boolean needsIntervention, String attentionGroup) {
    static TaskAttention of(Trigger task, TaskStore.RunViews runs) {
      var lastRun = runs.lastRun();
      var status = lastRun == null ? null : lastRun.status();
      boolean running = runs.active() != null || "running".equals(status);
      boolean intervention = task.pause() != null || (!running && "failed".equals(status));
      var group = intervention ? "issues" : running ? "running" : "completed".equals(status) ? "results" : "idle";
      return new TaskAttention(running, intervention, group);
    }
  }

  List<PanelRow> panelRows(SubjectContext subject, String scope, String status, String workspace,
      String selectedTask, String agentId) {
    var tasks = readable(subject, null, null, status).stream()
        .filter(task -> matchesScope(task.definition(), scope))
        .filter(task -> matchesWorkspace(task, workspace, selectedTask, agentId)).toList();
    return panelRows(subject, tasks);
  }

  static String panelTargetKind(TaskDefinition task) {
    return task.application() && AGENT_APP_ID.equals(task.appId()) ? AGENT_TARGET_KIND : task.targetKind();
  }

  private static boolean matchesScope(TaskDefinition task, String scope) {
    if (scope == null || scope.isEmpty()) return true;
    if (AGENT_TARGET_KIND.equals(scope)) return AGENT_TARGET_KIND.equals(panelTargetKind(task));
    if ("application".equals(scope)) return "application".equals(panelTargetKind(task));
    return scope.equals(task.targetKind()) || scope.equals(task.appId());
  }

  private static boolean matchesWorkspace(Trigger task, String workspace, String selectedTask, String agentId) {
    if (!"agent".equals(workspace)) return true;
    if (selectedTask != null) return selectedTask.equals(task.id());
    return agentId == null || agentId.isEmpty() || (task.definition().application()
        && "agents".equals(task.definition().appId())
        && agentId.equals(task.definition().applicationValues().path("agentId").textValue()));
  }

  private List<PanelRow> panelRows(SubjectContext subject, List<Trigger> tasks) {
    var actor = subject.identity();
    var names = capabilities.names(actor.domainId(), tasks);
    var runs = runViews(tasks, actor.userId());
    return orderedTasks(tasks, runs).map(task -> {
      var run = runs.get(task.id());
      return new PanelRow(view(task, run, names, actor.userId()), TaskAttention.of(task, run));
    }).toList();
  }

  PanelRow panelRecord(SubjectContext subject, String id) {
    var task = accessible(id, subject, Verb.USE, false);
    return panelRows(subject, List.of(task)).stream().findFirst().orElseThrow(PlatformTasks::missing);
  }

  JsonNode panelCounts(SubjectContext subject, String by, Function<String, String> label) {
    var tasks = readable(subject, null, null, null);
    var runs = runViews(tasks, subject.identity().userId());
    var result = array();
    if ("attention".equals(by)) {
      var groups = tasks.stream().filter(task -> runs.containsKey(task.id())).map(task -> TaskAttention.of(task, runs.get(task.id())).attentionGroup())
          .collect(Collectors.groupingBy(Function.identity(), Collectors.counting()));
      for (var key : List.of("issues", "results", "running"))
        result.add(object("key", key, "label", label.apply("platformSchedules.attention." + key),
            "count", groups.getOrDefault(key, 0L)));
      return result;
    }
    var groups = tasks.stream().filter(task -> runs.containsKey(task.id())).map(task -> panelTargetKind(task.definition()))
        .collect(Collectors.groupingBy(Function.identity(), Collectors.counting()));
    result.add(object("key", "", "label", label.apply("platformSchedules.panelFields.allApplications"),
        "count", runs.size()));
    for (var kind : targetKindLabels(label))
      result.add(object("key", kind.key(), "label", kind.label(), "count", groups.getOrDefault(kind.key(), 0L)));
    return result;
  }

  static List<TargetKindLabel> targetKindLabels(Function<String, String> label) {
    return List.of(
        new TargetKindLabel(AGENT_TARGET_KIND, label.apply("platformSchedules.targetKind.agent")),
        new TargetKindLabel("application", label.apply("platformSchedules.targetKind.application")),
        new TargetKindLabel("action", label.apply("Trigger.effect.action")),
        new TargetKindLabel("workflow", label.apply("platformSchedules.targetKind.workflow")));
  }

  private List<Trigger> readable(SubjectContext subject, String app, String kind, String status) {
    return store.candidates(subject.identity().domainId(), app, kind, status).stream()
        .filter(task -> canRead(subject, task)).toList();
  }

  List<Trigger> ontologyCenter(SubjectContext subject, String id) {
    return store.ontologyCenter(subject.identity().domainId(), id).stream()
        .filter(task -> canRead(subject, task)).toList();
  }

  public List<Name> ontologyNames(SubjectContext subject, Set<String> ids) {
    var domain = subject.identity().domainId();
    return store.ontologyDirectory(domain, ids).stream()
        .filter(row -> definitions.canRead(subject, CapabilityDefinitions.triggerAccess(domain, row.id(),
            row.creator(), row.status(), row.coauthors(), Verb.USE)))
        .map(row -> new Name(row.id(), row.title(), null, row.targetKind())).toList();
  }

  List<Trigger> ontologyIncoming(SubjectContext subject, String kind, String targetId) {
    var readable = store.ontologyIncoming(subject.identity().domainId(), kind, targetId).stream()
        .filter(task -> canRead(subject, task)).toList();
    var statuses = store.lastRunStatuses(readable.stream().map(Trigger::id).toList());
    return readable.stream().sorted(listOrder(statuses::get)).toList();
  }

  private boolean canRead(SubjectContext subject, Trigger task) {
    return definitions.canRead(subject, access(task, Verb.USE));
  }

  public List<Trigger> policyTargets(SubjectContext subject) {
    return readable(subject, null, null, null).stream()
        .filter(task -> !Trigger.PENDING_REVIEW.equals(task.status())).toList();
  }

  public JsonNode targets() { return targets(definitions.subject(current())); }

  JsonNode targets(SubjectContext subject) { return capabilities.targets(subject); }

  ObjectNode panelForm(SubjectContext subject, String id) {
    var task = accessible(id, subject, Verb.USE, false);
    return object("task", view(task, subject.identity().userId()),
        "edit", definitions.decide(subject, access(task, Verb.EDIT)));
  }

  ObjectNode panelCreateForm() { return object("timeZone", zone()); }

  public JsonNode form(String appId, JsonNode input, String locale) {
    keys(input, "values", "changedField", "taskId", "timeZone");
    content(input.get("values"));
    if (!input.has("changedField") || !input.has("taskId")) throw bad("Missing application form fields");
    String field = optionalText(input, "changedField");
    if (field != null && (field.isEmpty() || field.length() > 256)) throw bad("Invalid changedField");
    String task = optionalText(input, "taskId");
    var user = current();
    if (task != null) accessible(task, user, Verb.EDIT, false);
    String zone = text(input, "timeZone");
    ZoneId.of(zone);
    var provider = application(appId, user);
    var actor = onlineActor(user, locale);
    return provider.form(new ScheduleApplication.FormInput(input.get("values"), field, task, zone), actor);
  }

  private ScheduleApplication application(String appId, User user) {
    var provider = applications.require(appId, user.getDomainId());
    if (!applications.canEnter(appId, user))
      throw new ScheduleException(403, "PERMISSION_DENIED", "Application entry permission is required");
    return provider;
  }

  private static List<String> coauthors(JsonNode input, List<String> previous) {
    if (!input.has("coauthorIds")) return previous;
    var values = input.get("coauthorIds");
    if (!values.isArray()) throw bad("coauthorIds must be a member ID array");
    return StreamSupport.stream(values.spliterator(), false).map(item -> {
      if (!item.isTextual() || item.textValue().isBlank()) throw bad("Invalid coauthor member ID");
      return item.textValue();
    }).distinct().toList();
  }

  private void requireNewCoauthors(User actor, List<String> coauthors, List<String> previous) {
    var existing = Set.copyOf(previous);
    for (String id : coauthors) {
      if (existing.contains(id) || actor.getId().equals(id)) continue;
      var member = identity.creator(actor.getDomainId(), id);
      if (member == null || !member.isEnable() || !id.equals(member.getId()))
        throw bad("Coauthor must be an active member of this domain: " + id);
    }
  }

  private static String executorId(JsonNode input, String creator) {
    String id = optionalText(input, "executorId");
    if (id == null) return creator;
    if (id.isBlank()) throw bad("Invalid executor member ID");
    return id;
  }

  /**
   * Publishing a trigger that runs as another member, or that a public ingress lets anyone start, needs the
   * trigger change operation; the publisher is recorded as its reviewer.
   */
  private String review(User actor, TaskDefinition definition, String executor, String author, List<String> coauthors) {
    if (!definition.publicIngress() && actor.getId().equals(executor)
        && (author.equals(executor) || coauthors.contains(executor))) return null;
    definitions.require(definitions.subject(actor), new Management(CHANGE));
    return actor.getId();
  }

  private Prepared prepare(TaskDefinition definition, User editor, String effectiveExecutor, String locale, boolean publish) {
    var member = executor(editor, effectiveExecutor);
    boolean self = member.getId().equals(editor.getId());
    if (!definition.application()) {
      if (publish) capabilities.authorize(definition, member, locale);
      else capabilities.verifyTarget(definition, editor.getDomainId(), locale);
      boolean needsKey = publish && List.of("workflow", "agentMailbox").contains(definition.activation().kind());
      if (needsKey && self) credentials.prepareForSetup(editor);
      return new Prepared(definition, array());
    }
    var provider = application(definition.appId(), publish ? member : editor);
    boolean needsKey = publish && provider.remote();
    String existingKey = null;
    if (needsKey && !self) {
      try {
        existingKey = credentials.forOwner(member.getDomainId(), member.getId());
      } catch (UserCredentials.Invalid ignored) {
        // The scheduler will issue a background credential for an active executor when due.
      }
    }
    var actor = !publish || self || (needsKey && existingKey == null)
        ? onlineActor(editor, locale)
        : backgroundActor(member, existingKey, locale);
    var validated = provider.validate(definition, actor);
    if (needsKey && self) credentials.prepareForSetup(editor);
    return new Prepared(definition.validated(validated), validated.summary());
  }

  private static Instant next(Prepared prepared, boolean enabled) {
    if (!enabled || !prepared.definition().scheduled()) return null;
    var now = Instant.now();
    return prepared.definition().next(now, now);
  }

  public Created create(UUID key, JsonNode input, String locale, boolean enabled) {
    var user = current();
    var subject = definitions.subject(user);
    definitions.require(subject, ObjectSave.request(Kind.TRIGGER));
    var definition = TaskDefinition.input(input, zone(), false);
    String id = key.toString();
    String executor = executorId(input, user.getId());
    var coauthors = coauthors(input, List.of());
    String reviewer = enabled ? review(user, definition, executor, user.getId(), coauthors) : null;
    var secured = sourceSecrets == null
        ? new TriggerSourceSecrets.Prepared(definition, object())
        : sourceSecrets.prepare(id, definition);
    var previous = store.get(id, false);
    if (previous != null) return replay(previous, user, secured.definition(), executor, coauthors, enabled);
    requireNewCoauthors(user, coauthors, List.of());
    var prepared = prepare(secured.definition(), user, executor, locale, enabled);
    return transactions.execute(tx -> {
      credentials.lockOwner(user.getDomainId(), user.getId());
      var old = store.get(id, false);
      if (old != null) return replay(old, user, prepared.definition(), executor, coauthors, enabled);
      requireCapacity(definition, user.getDomainId(), user.getId());
      String notifyEmailSetBy = definition.notifyEmail() == null ? null : user.getId();
      if (!store.insert(id, user.getDomainId(), user.getId(), executor, coauthors, prepared.definition(), notifyEmailSetBy,
          prepared.summary(), locale, enabled ? Trigger.PUBLISHED : Trigger.PENDING_REVIEW, reviewer, next(prepared, enabled), enabled))
        throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused");
      if (sourceSecrets != null) sourceSecrets.save(id, secured.sealed());
      return new Created(view(store.get(id, false), user), true);
    });
  }

  private Created replay(Trigger old, User user, TaskDefinition definition, String executor, List<String> coauthors, boolean enabled) {
    if (old.domain().equals(user.getDomainId()) && old.creator().equals(user.getId()) && old.enabled() == enabled
        && old.executor().equals(executor) && old.coauthors().equals(coauthors) && old.definition().equals(definition))
      return new Created(view(old, user), false);
    throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused");
  }

  public JsonNode update(String id, JsonNode input, String locale) {
    var user = current();
    definitions.require(definitions.subject(user), ObjectSave.request(Kind.TRIGGER));
    var old = accessible(id, user, Verb.EDIT, false);
    long expected = revision(input);
    checkRevision(old, expected);
    requireIdle(id);
    var definition = TaskDefinition.input(input, zone(), true);
    String executor = executorId(input, old.creator());
    var coauthors = coauthors(input, old.coauthors());
    requireNewCoauthors(user, coauthors, old.coauthors());
    boolean publish = Trigger.PUBLISHED.equals(old.status());
    String reviewer = publish ? review(user, definition, executor, old.creator(), old.coauthors()) : old.reviewer();
    var secured = sourceSecrets == null
        ? new TriggerSourceSecrets.Prepared(definition, object())
        : sourceSecrets.prepare(id, definition);
    var prepared = prepare(secured.definition(), user, executor, locale, publish);
    return transactions.execute(tx -> {
      credentials.lockOwner(old.domain(), old.creator());
      var task = accessible(id, user, Verb.EDIT, true);
      checkRevision(task, expected);
      requireIdle(id);
      if (!Objects.equals(task.definition().appId(), definition.appId()))
        requireCapacity(definition, task.domain(), task.creator());
      String notifyEmail = definition.notifyEmail();
      String notifyEmailSetBy = task.notifyEmailSetBy();
      if (!Objects.equals(notifyEmail, task.definition().notifyEmail())) {
        notifyEmailSetBy = notifyEmail == null ? null : user.getId();
      }
      store.update(id, executor, coauthors, prepared.definition(), notifyEmailSetBy, prepared.summary(),
          locale, reviewer, publish, next(prepared, task.enabled()));
      if (sourceSecrets != null) sourceSecrets.save(id, secured.sealed());
      return view(store.get(id, false), user);
    });
  }

  public JsonNode enabled(String id, JsonNode input, String locale) {
    keys(input, "enabled", "revision");
    if (!input.path("enabled").isBoolean()) throw bad("Missing enabled flag");
    return lifecycle(id, null, input.get("enabled").booleanValue(), revision(input), locale);
  }

  public JsonNode status(String id, JsonNode input, String locale) {
    keys(input, "status", "revision", "enabled");
    String status = text(input, "status");
    if (!Trigger.STATUSES.contains(status)) throw bad("Invalid status");
    if (input.has("enabled") && !input.get("enabled").isBoolean()) throw bad("Invalid enabled flag");
    return lifecycle(id, status, Trigger.PUBLISHED.equals(status) && input.path("enabled").asBoolean(true), revision(input), locale);
  }

  private JsonNode lifecycle(String id, String status, boolean enabled, long revision, String locale) {
    var user = current();
    var previous = accessible(id, user, Verb.EDIT, false);
    checkRevision(previous, revision);
    String state = status == null ? previous.status() : status;
    if (enabled && !Trigger.PUBLISHED.equals(state)) throw bad("Publish a trigger before enabling it");
    boolean publish = Trigger.PUBLISHED.equals(status);
    String reviewer = publish || enabled
        ? review(user, previous.definition(), previous.executor(), previous.creator(), previous.coauthors())
        : previous.reviewer();
    var prepared = publish || enabled ? prepare(previous.definition(), user, previous.executor(), locale, true) : null;
    return transactions.execute(tx -> {
      var task = accessible(id, user, Verb.EDIT, true);
      checkRevision(task, revision);
      store.lifecycle(id, state, enabled, reviewer, publish, next(prepared, enabled));
      return view(store.get(id, false), user);
    });
  }

  public void delete(String id, String ifMatch) {
    if (!ifMatch.matches("\"[1-9][0-9]*\"")) throw bad("A quoted revision is required");
    long expected = Long.parseLong(ifMatch.substring(1, ifMatch.length() - 1));
    var user = current();
    transactions.executeWithoutResult(tx -> {
      var task = accessible(id, user, Verb.EDIT, true);
      checkRevision(task, expected);
      requireIdle(id);
      store.jdbc().update("DELETE FROM trigger_def WHERE id=?", id);
      if (authorizationPolicies != null && task.domain() != null && !task.domain().isBlank()) {
        authorizationPolicies.retireObject(new ObjectTarget(task.domain(), Kind.TRIGGER, id));
      }
    });
  }

  /**
   * Starts one run now as the caller. A preview caller is refused before anything is admitted, whatever the target: the
   * run executes it on the spot, and an Action, a workflow or an application all go on to write business data. Saving
   * the trigger and its scheduled runs are not this.
   */
  public JsonNode manual(String id, UUID runId, String locale, boolean preview) {
    var user = current();
    var task = accessible(id, user, Verb.USE, false);
    if (preview) throw new ScheduleException(422, PreviewExecution.WRITE_CODE, PreviewExecution.WRITE_MESSAGE);
    var old = store.run(runId);
    if (old != null) return replayRun(id, old, user);
    prepare(task.definition(), user, user.getId(), locale, true);
    return transactions.execute(tx -> {
      var locked = accessible(id, user, Verb.USE, true);
      checkRevision(locked, task.revision());
      var existing = store.run(runId);
      if (existing != null) return replayRun(id, existing, user);
      requireIdle(id);
      var run = store.admit(locked, user.getId(), runId, "manual", null);
      if (run == null) throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused");
      return run.wire(user.getId());
    });
  }

  /**
   * Admit one CloudEvent sent to the HTTP ingress. A public ingress admits it as the trigger executor whoever sends
   * it, within its per-minute limit, and answers with the run id and status only; every other trigger admits it as
   * the signed-in caller.
   */
  public JsonNode event(String id, java.io.InputStream input, UUID idempotencyKey, String locale, boolean preview)
      throws java.io.IOException {
    var task = store.get(id, false);
    boolean anonymous = task != null && task.definition().publicIngress();
    User caller = anonymous ? null : current();
    JsonNode body;
    try {
      if (anonymous) {
        // Bound the actual wire bytes before parsing, including requests without Content-Length.
        int limit = task.definition().maxEventKiB();
        int bytes = limit * 1024;
        byte[] payload = input.readNBytes(bytes + 1);
        if (payload.length > bytes)
          throw new ScheduleException(413, "EVENT_TOO_LARGE", "The event exceeds " + bytes + " bytes",
              Map.of("message", new LocalizedMessage("platformSchedules.publicEvent.tooLarge", limit)));
        body = JSON.readTree(payload);
      } else {
        body = JSON.readTree(input);
      }
    } catch (com.fasterxml.jackson.core.JsonProcessingException error) {
      throw bad("Invalid CloudEvent JSON");
    }
    var event = CloudEvent.parse(body, idempotencyKey);
    if (!anonymous) return admitEvent(id, event, caller, true, locale, preview).wire(caller.getId());
    var run = admitEvent(id, event, activeExecutor(task), false, task.locale(), preview);
    return object("id", run.id(), "status", run.status());
  }

  /** Admit one broker-sourced CloudEvent as the trigger executor. Called by the MQ ingress supervisor. */
  public JsonNode eventFromIngress(String id, CloudEvent event) {
    var task = store.get(id, false);
    if (task == null) throw missing();
    var executor = activeExecutor(task);
    return admitEvent(id, event, executor, false, task.locale(), false).wire(executor.getId());
  }

  private User activeExecutor(Trigger task) {
    var executor = identity.creator(task.domain(), task.executor());
    if (executor == null || !executor.isEnable())
      throw new ScheduleException(422, "TARGET_UNAVAILABLE", "The Trigger executor is unavailable");
    return executor;
  }

  /**
   * An event sent from the executor's own signed-in session prepares that member's background credential as a manual
   * run does. An event admitted on the executor's behalf (a broker or a public HTTP ingress) only checks the target:
   * dispatch obtains the credential for an active executor.
   */
  private TaskStore.Run admitEvent(String id, CloudEvent event, User user, boolean online, String locale,
      boolean preview) {
    var subject = definitions.subject(user);
    var task = accessible(id, subject, Verb.USE, false);
    if (preview) throw new ScheduleException(422, PreviewExecution.WRITE_CODE, PreviewExecution.WRITE_MESSAGE);
    if (!task.definition().eventDriven())
      throw bad("This trigger does not accept events");
    if (!task.enabled() || !Trigger.PUBLISHED.equals(task.status()))
      throw new ScheduleException(409, "TRIGGER_DISABLED", "Publish and enable the trigger before sending events");
    var ingress = task.definition().source().ingress();
    var acceptedTypes = new java.util.ArrayList<String>();
    ingress.path("eventTypes").forEach(type -> acceptedTypes.add(type.asText()));
    if (!event.accepts(acceptedTypes))
      throw new ScheduleException(422, "EVENT_TYPE_NOT_ACCEPTED", "The trigger does not accept this event type");
    String trigger = task.definition().source().ingressKind();
    var old = store.run(event.id());
    if (old != null) return replayEvent(id, old, user, trigger);
    var definition = task.definition().withEvent(event);
    String orderingKey = task.definition().orderingKey(event.data());
    if (online) prepare(definition, user, user.getId(), locale, true);
    else capabilities.authorize(definition, user, locale);
    return transactions.execute(tx -> {
      var locked = accessible(id, subject, Verb.USE, true);
      checkRevision(locked, task.revision());
      var existing = store.run(event.id());
      if (existing != null) return replayEvent(id, existing, user, locked.definition().source().ingressKind());
      if (locked.definition().publicIngress()) {
        int limit = locked.definition().maxPerMinute();
        if (store.admittedInLastMinute(id) >= limit)
          throw new ScheduleException(429, "RATE_LIMITED", "The trigger admits at most " + limit + " events per minute",
              Map.of("message", new LocalizedMessage("platformSchedules.publicEvent.rateLimited", limit)));
      }
      var run = store.admitEvent(locked, user.getId(), event.id(), trigger, definition, orderingKey);
      if (run == null) throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT", "Event id was already used");
      return run;
    });
  }

  private TaskStore.Run replayEvent(String id, TaskStore.Run old, User actor, String trigger) {
    if (id.equals(old.taskId()) && trigger.equals(old.trigger())
        && actor.getId().equals(old.snapshot().executorId()))
      return old;
    throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT", "Event id was already used");
  }

  public JsonNode cancel(String id, UUID runId, JsonNode input, String locale) {
    keys(input, "reason");
    String reason = optionalText(input, "reason");
    if (reason != null && reason.length() > 2000) throw bad("Cancellation reason is too long");
    var user = current();
    var task = accessible(id, user, Verb.USE, false);
    var run = run(task, runId, user.getId());
    if (List.of("completed", "failed", "skipped", "cancelled").contains(run.status()))
      return run.wire(user.getId());

    if ("running".equals(run.status()) && run.dispatchedAt() != null) {
      var definition = run.snapshot().definition();
      if (!List.of("workflow", "agentMailbox").contains(definition.activation().kind()))
        throw new ScheduleException(409, "CANCEL_UNSUPPORTED",
            "This running activation cannot be cancelled remotely");
      for (int attempt = 0; attempt < 20 && !run.hasAcceptedPraxisHandle(); attempt++) {
        try {
          Thread.sleep(100);
        } catch (InterruptedException interrupted) {
          Thread.currentThread().interrupt();
          throw new ScheduleException(503, "INTERRUPTED", "Cancellation was interrupted");
        }
        run = store.run(runId);
      }
      if (!run.hasAcceptedPraxisHandle())
        throw new ScheduleException(409, "RUN_HANDLE_PENDING",
            "The activation is starting; retry cancellation");
      var executor = identity.creator(run.snapshot().domainId(), run.snapshot().executorId());
      if (executor == null || !executor.isEnable())
        throw new ScheduleException(422, "TARGET_UNAVAILABLE",
            "The Trigger executor is no longer active");
      var execution = run.execution();
      var actor = new ScheduleApplication.Actor(
          executor,
          identity.dataPermission(execution.domainId(), execution.executorId()),
          null,
          credentials.forOwner(execution.domainId(), execution.executorId()),
          locale);
      try {
        if ("workflow".equals(definition.activation().kind()))
          capabilities.cancelWorkflow(execution, actor, run.handle());
        else
          capabilities.cancelAgentMailbox(execution, actor, run.handle());
      } catch (ScheduleException error) {
        throw error;
      } catch (Exception error) {
        throw new ScheduleException(503, "DEPENDENCY_UNAVAILABLE",
            io.ontomato.dataengine.util.ErrorText.programError(error, locale));
      }
    }

    return transactions.execute(tx -> {
      var locked = accessible(id, user, Verb.USE, true);
      var current = run(locked, runId, user.getId());
      if (List.of("completed", "failed", "skipped", "cancelled").contains(current.status()))
        return current.wire(user.getId());
      store.cancel(runId);
      return store.run(runId).wire(user.getId());
    });
  }

  public JsonNode retry(String id, UUID sourceRunId, UUID newRunId, String locale) {
    var user = current();
    var task = accessible(id, user, Verb.USE, false);
    var source = run(task, sourceRunId, user.getId());
    if (!List.of("failed", "cancelled", "skipped").contains(source.status()))
      throw new ScheduleException(409, "RETRY_UNSUPPORTED",
          "Only failed, cancelled or skipped runs can be retried");
    var previous = store.run(newRunId);
    if (previous != null) return replayRetry(id, previous, user);

    var definition = source.snapshot().definition();
    String orderingKey = null;
    boolean event = definition.eventDriven();
    if (event) {
      JsonNode config = definition.activationConfig();
      JsonNode eventNode = config.path("variables").path("event");
      if (!eventNode.isObject())
        eventNode = config.path("input").path("event");
      if (!eventNode.isObject()) throw new ScheduleException(409, "RETRY_UNSUPPORTED",
          "The event payload is unavailable");
      var retried = (ObjectNode) eventNode.deepCopy();
      retried.put("id", newRunId.toString());
      var cloudEvent = CloudEvent.parse(retried, null);
      definition = definition.withEvent(cloudEvent);
      orderingKey = source.snapshot().definition().orderingKey(cloudEvent.data());
    }
    var retryDefinition = definition;
    var retryOrderingKey = orderingKey;
    prepare(retryDefinition, user, source.snapshot().executorId(), locale, true);
    return transactions.execute(tx -> {
      var locked = accessible(id, user, Verb.USE, true);
      var existing = store.run(newRunId);
      if (existing != null) return replayRetry(id, existing, user);
      var admitted = event
          ? store.admitEvent(locked, source.snapshot().executorId(), newRunId,
              retryDefinition.source().ingressKind(), retryDefinition, retryOrderingKey)
          : store.admit(locked, source.snapshot().executorId(), newRunId,
              source.trigger(), null, retryDefinition);
      if (admitted == null)
        throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT",
            "Retry idempotency key was already used");
      return admitted.wire(source.snapshot().executorId());
    });
  }

  private JsonNode replayRetry(String taskId, TaskStore.Run existing, User actor) {
    if (taskId.equals(existing.taskId())
        && actor.getId().equals(existing.snapshot().executorId()))
      return existing.wire(actor.getId());
    throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT",
        "Retry idempotency key was already used");
  }

  private JsonNode replayRun(String id, TaskStore.Run old, User actor) {
    if (id.equals(old.taskId()) && "manual".equals(old.trigger()) && actor.getId().equals(old.snapshot().executorId()))
      return old.wire(actor.getId());
    throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT", "Idempotency key reused");
  }

  public JsonNode detail(String id) {
    return detail(definitions.subject(current()), id);
  }

  JsonNode detail(SubjectContext subject, String id) {
    return view(accessible(id, subject, Verb.USE, false), subject.identity().userId());
  }

  private TaskStore.Run run(Trigger task, UUID runId, String member) {
    var run = store.run(runId);
    if (run == null || !task.id().equals(run.taskId()) || !task.domain().equals(run.snapshot().domainId())
        || !(member.equals(run.snapshot().executorId()) || run.snapshot().executorId() == null && member.equals(task.creator())))
      throw missing();
    return run;
  }

  public JsonNode detail(String id, UUID runId) {
    return detail(definitions.subject(current()), id, runId);
  }

  JsonNode detail(SubjectContext subject, String id, UUID runId) {
    var member = subject.identity().userId();
    return run(accessible(id, subject, Verb.USE, false), runId, member).wire(member);
  }

  public JsonNode history(String id, String cursor, int limit) {
    return history(definitions.subject(current()), id, cursor, limit);
  }

  JsonNode history(SubjectContext subject, String id, String cursor, int limit) {
    return history(accessible(id, subject, Verb.USE, false), subject.identity().userId(), cursor, limit);
  }

  private JsonNode history(Trigger task, String member, String cursor, int limit) {
    var page = runPage(task, member, cursor, limit);
    return object("runs", page.runs().stream().map(run -> run.wire(member)).toList(), "nextCursor", page.nextCursor());
  }

  private record RunPage(List<TaskStore.Run> runs, String nextCursor) {}

  private RunPage runPage(Trigger task, String member, String cursor, int limit) {
    if (limit < 1 || limit > 100) throw bad("Invalid limit");
    var after = cursor == null ? null : run(task, UUID.fromString(cursor), member);
    var rows = store.history(task, member, after == null ? null : after.startedAt(), after == null ? null : after.id(), limit + 1);
    var selected = rows.subList(0, Math.min(limit, rows.size()));
    return new RunPage(selected, rows.size() > limit ? selected.getLast().id().toString() : null);
  }

  Object panelRunRecords(SubjectContext subject, String id, String cursor, Function<String, String> labels,
      Function<Collection<String>, Map<String, String>> principalNames) {
    var task = accessible(id, subject, Verb.USE, false);
    var member = subject.identity().userId();
    var page = runPage(task, member, cursor, 20);
    return new TriggerRunRecords(labels, principalNames).page(page.runs(), page.nextCursor(), member);
  }

  Object panelRunRecord(SubjectContext subject, String id, UUID runId, Function<String, String> labels,
      Function<Collection<String>, Map<String, String>> principalNames) {
    var task = accessible(id, subject, Verb.USE, false);
    var member = subject.identity().userId();
    var records = new TriggerRunRecords(labels, principalNames);
    if (runId != null) return records.detail(run(task, runId, member), member, null);
    var page = runPage(task, member, null, 1);
    var pause = pauseView(task, member);
    if (page.runs().isEmpty()) return records.noRun(id, task.definition().timeZone(), pause);
    return records.detail(page.runs().getFirst(), member, pause);
  }
}
