package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.bean.trigger.Trigger;
import jakarta.annotation.PostConstruct;
import java.nio.charset.StandardCharsets;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import javax.sql.DataSource;
import org.springframework.context.annotation.DependsOn;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import org.springframework.stereotype.Repository;

@Repository
@DependsOn("functionDao")
public class TaskStore {
  private static final String LAST_RUN_FOR_TASK =
      "FROM trigger_run WHERE task_id=t.id ORDER BY started_at DESC,id DESC LIMIT 1";
  private final JdbcTemplate db;
  private final DataSource source;

  public TaskStore(JdbcTemplate db, DataSource source) {
    this.db = db;
    this.source = source;
  }

  public JdbcTemplate jdbc() { return db; }

  @PostConstruct
  void initialize() {
    if (Boolean.TRUE.equals(db.queryForObject("SELECT to_regclass('platform_task') IS NOT NULL OR "
        + "EXISTS(SELECT FROM information_schema.columns WHERE table_schema=current_schema() "
        + "AND table_name='trigger_def' AND column_name='condition_kind')", Boolean.class)))
      throw new IllegalStateException("Convert legacy trigger and schedule definitions before starting DataRAG");
    createTables();
  }

  void createTables() {
    new ResourceDatabasePopulator(new ClassPathResource("triggers.sql")).execute(source);
  }

  public record Failure(String code, String message) {}
  record QueueCandidate(UUID id, String taskId, String orderingKey, int maxConcurrency) {}

  public record Snapshot(
      String domainId, String creatorId, TaskDefinition definition, JsonNode summary,
      String locale, long taskRevision, String executorId, int version, String notifyEmailSetBy) {
    JsonNode wire(boolean owner) {
      return object(
          "title", owner ? definition.title() : "Historical execution", "description", owner ? definition.description() : null,
        "mode", definition.mode(), "source", definition.source(), "appId", definition.appId(),
        "targetKind", definition.targetKind(), "targetId", owner ? definition.targetId() : null,
          "activation", definition.activation(),
          "content", owner ? definition.content() : object(), "formRevision", owner ? definition.formRevision() : null,
          "frequency", definition.frequency(), "creatorId", creatorId, "domainId", domainId, "executorId", executorId, "version", version,
          "summary", owner ? summary : array(), "timeZone", definition.timeZone(), "notifyEmail", owner ? definition.notifyEmail() : null,
          "locale", locale, "taskRevision", taskRevision);
    }
  }

  public record Run(
      UUID id, String taskId, Snapshot snapshot, String trigger, String status,
      Instant scheduledAt, Instant startedAt, Instant finishedAt, Instant dispatchedAt, Instant deadline,
      JsonNode handle, JsonNode resultLink, String resultSummary, JsonNode executionDetails,
      Failure error, String result, Long spendTime) {
    public ScheduleApplication.Execution execution() {
      return new ScheduleApplication.Execution(taskId, id, snapshot.domainId(), snapshot.executorId(),
          snapshot.definition(), snapshot.locale(), trigger, scheduledAt, startedAt);
    }

    boolean hasAcceptedPraxisHandle() {
      return handle != null && !handle.isEmpty() && executionDetails != null;
    }

    public JsonNode summaryView(String member) {
      boolean owner = member.equals(snapshot.executorId());
      return object(
          "id", id, "taskId", taskId, "trigger", trigger, "status", status,
          "scheduledAt", scheduledAt, "startedAt", startedAt, "finishedAt", finishedAt,
          "error", owner ? error : null,
          "resultSummary", owner ? resultSummary : null, "resultLink", owner ? resultLink : null,
          "spendTime", spendTime);
    }

    public JsonNode wire(String member) {
      var value = (com.fasterxml.jackson.databind.node.ObjectNode) summaryView(member);
      boolean owner = member.equals(snapshot.executorId());
      value.set("snapshot", snapshot.wire(owner));
      value.set("result", JSON.valueToTree(owner ? result : null));
      value.set("executionDetails", owner ? JSON.valueToTree(executionDetails) : object("legacyIdentity", "unknown"));
      return value;
    }
  }

  private static Instant instant(ResultSet row, String key) throws SQLException {
    var value = row.getTimestamp(key);
    return value == null ? null : value.toInstant();
  }

  private static JsonNode json(ResultSet row, String key) throws SQLException {
    String value = row.getString(key);
    return value == null ? null : parse(value);
  }

  public static Timestamp timestamp(Instant value) { return value == null ? null : Timestamp.from(value); }

  private static Trigger task(ResultSet row, int index) throws SQLException {
    var definition = new TaskDefinition(row.getString("title"), row.getString("app_id"), json(row, "content"),
        row.getString("form_revision"), json(row, "frequency"), row.getString("time_zone"), row.getString("notify_email"),
        row.getString("description"), row.getString("target_kind"), row.getString("target_id"));
    List<String> coauthors = JSON.convertValue(json(row, "coauthor_ids"), new com.fasterxml.jackson.core.type.TypeReference<>() {});
    return new Trigger(row.getString("id"), row.getString("domain_id"), row.getString("creator_id"),
        row.getString("executor_id"), coauthors, row.getString("reviewed_by"), row.getString("status"), row.getInt("version"),
        definition, row.getString("notify_email_set_by"), json(row, "summary"), row.getString("locale"), row.getBoolean("enabled"),
        row.getString("pause_code") == null ? null : new Failure(row.getString("pause_code"), row.getString("pause_message")),
        instant(row, "next_run_at"), instant(row, "last_fired_at"), row.getLong("revision"),
        instant(row, "created_at"), instant(row, "updated_at"));
  }

  private static Run mapRun(ResultSet row, int index) throws SQLException {
    Snapshot snapshot;
    try {
      snapshot = JSON.treeToValue(json(row, "definition_snapshot"), Snapshot.class);
    } catch (JsonProcessingException error) {
      throw new SQLException("Invalid execution snapshot", error);
    }
    return new Run(row.getObject("id", UUID.class), row.getString("task_id"), snapshot, row.getString("trigger"),
        row.getString("status"), instant(row, "scheduled_at"), instant(row, "started_at"), instant(row, "finished_at"),
        instant(row, "dispatched_at"), instant(row, "deadline"), json(row, "handle"), json(row, "result_link"),
        row.getString("result_summary"), json(row, "execution_details"),
        row.getString("error_code") == null ? null : new Failure(row.getString("error_code"), row.getString("error_message")),
        row.getString("result"), row.getObject("spend_time", Long.class));
  }

  public Trigger get(String id, boolean lock) {
    return db.query("SELECT * FROM trigger_def WHERE id=?" + (lock ? " FOR UPDATE" : ""), TaskStore::task, id)
        .stream().findFirst().orElse(null);
  }

  public List<Trigger> candidates(String domain, String app, String kind, String status) {
    return db.query("""
        SELECT t.* FROM trigger_def t WHERE t.domain_id=? AND (?::text IS NULL OR t.app_id=?)
        AND (?::text IS NULL OR t.target_kind=?) AND (?::text IS NULL OR t.status=?)
        """, TaskStore::task, domain, app, app, kind, kind, status, status);
  }

  List<Trigger> ontologyCenter(String domain, String id) {
    return db.query("SELECT * FROM trigger_def WHERE domain_id=? AND id=?", TaskStore::task, domain, id);
  }

  record TriggerDirectoryEntry(String id, String title, String targetKind, String creator, String status, List<String> coauthors) {}

  List<TriggerDirectoryEntry> ontologyDirectory(String domain, Set<String> ids) {
    if (ids.isEmpty()) return List.of();
    return new NamedParameterJdbcTemplate(db).query("""
        SELECT id, title, target_kind, creator_id, status, coauthor_ids
        FROM trigger_def WHERE domain_id=:domain AND id IN (:ids)
        """, Map.of("domain", domain, "ids", ids), (row, index) -> new TriggerDirectoryEntry(row.getString("id"),
            row.getString("title"), row.getString("target_kind"), row.getString("creator_id"), row.getString("status"),
            JSON.convertValue(json(row, "coauthor_ids"), new com.fasterxml.jackson.core.type.TypeReference<>() {})));
  }

  List<Trigger> ontologyIncoming(String domain, String kind, String targetId) {
    return db.query("SELECT * FROM trigger_def WHERE domain_id=? AND target_kind=? AND target_id=?",
        TaskStore::task, domain, kind, targetId);
  }

  public Set<String> registeredIds(String domain, Set<String> ids) {
    return Set.copyOf(new NamedParameterJdbcTemplate(db).queryForList(
        "SELECT id FROM trigger_def WHERE domain_id=:domain AND id IN (:ids)",
        Map.of("domain", domain, "ids", ids), String.class));
  }

  public long creatorCount(String domain, String creator, String app) {
    return db.queryForObject("SELECT count(*) FROM trigger_def WHERE domain_id=? AND creator_id=? AND app_id=?",
        Long.class, domain, creator, app);
  }

  public List<Trigger> pausedWithCodes(Set<String> pauseCodes) {
    if (pauseCodes == null || pauseCodes.isEmpty()) return List.of();
    return new NamedParameterJdbcTemplate(db).query("""
        SELECT * FROM trigger_def WHERE status='PUBLISHED' AND enabled AND pause_code IN (:codes)
        ORDER BY updated_at,id
        """, Map.of("codes", pauseCodes), TaskStore::task);
  }

  public boolean resumePaused(Trigger trigger, String expectedPauseCode, Instant next) {
    return db.update("""
        UPDATE trigger_def SET pause_code=NULL,pause_message=NULL,next_run_at=?,revision=revision+1,updated_at=now()
        WHERE id=? AND revision=? AND status='PUBLISHED' AND enabled AND pause_code=?
        """, timestamp(next), trigger.id(), trigger.revision(), expectedPauseCode) == 1;
  }

  public List<Trigger> due(Instant now) {
    return db.query("""
        SELECT * FROM trigger_def WHERE status='PUBLISHED' AND enabled AND pause_code IS NULL AND next_run_at<=?
        ORDER BY next_run_at,id LIMIT 100 FOR UPDATE SKIP LOCKED
        """, TaskStore::task, timestamp(now));
  }

  public List<Trigger> messageIngressTriggers() {
    return db.query("""
        SELECT * FROM trigger_def
         WHERE status='PUBLISHED' AND enabled AND pause_code IS NULL
           AND content->'source'->>'kind'='event'
           AND content->'source'->'ingress'->>'kind' IN ('kafka','rabbitmq','activemq')
         ORDER BY domain_id,id
         """, TaskStore::task);
  }

  public void advance(Trigger trigger, Instant next, Instant lastFiredAt) {
    db.update("UPDATE trigger_def SET next_run_at=?,last_fired_at=? WHERE id=?",
        timestamp(next), timestamp(lastFiredAt), trigger.id());
  }

  public boolean insert(String id, String domain, String creator, String executor, List<String> coauthors,
      TaskDefinition definition, String notifyEmailSetBy, JsonNode summary, String locale, String status, String reviewer, Instant next, boolean enabled) {
    return db.update("""
        INSERT INTO trigger_def(id,domain_id,creator_id,executor_id,coauthor_ids,app_id,title,description,
        target_kind,target_id,content,form_revision,summary,frequency,time_zone,notify_email,notify_email_set_by,locale,status,reviewed_by,next_run_at,enabled)
        VALUES(?,?,?,?,?::jsonb,?,?,?,?,?,?::jsonb,?,?::jsonb,?::jsonb,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING
        """, id, domain, creator, executor, JSON.valueToTree(coauthors).toString(), definition.appId(),
        definition.title(), definition.description(), definition.targetKind(), definition.targetId(), definition.content().toString(),
        definition.formRevision(), summary.toString(), definition.frequency().toString(), definition.timeZone(), definition.notifyEmail(),
        notifyEmailSetBy, locale, status, reviewer, timestamp(next), enabled) == 1;
  }

  public void update(String id, String executor, List<String> coauthors, TaskDefinition definition,
      String notifyEmailSetBy, JsonNode summary, String locale, String reviewer, boolean publish, Instant next) {
    db.update("""
        UPDATE trigger_def SET executor_id=?,coauthor_ids=?::jsonb,title=?,description=?,app_id=?,target_kind=?,target_id=?,
        content=?::jsonb,form_revision=?,summary=?::jsonb,frequency=?::jsonb,time_zone=?,notify_email=?,notify_email_set_by=?,locale=?,
        reviewed_by=?,version=version+?,next_run_at=?,pause_code=NULL,pause_message=NULL,revision=revision+1,updated_at=now() WHERE id=?
        """, executor, JSON.valueToTree(coauthors).toString(), definition.title(), definition.description(), definition.appId(),
        definition.targetKind(), definition.targetId(), definition.content().toString(), definition.formRevision(), summary.toString(),
        definition.frequency().toString(), definition.timeZone(), definition.notifyEmail(), notifyEmailSetBy, locale, reviewer, publish ? 1 : 0, timestamp(next), id);
  }

  public void updateCoauthors(String id, String domainId, List<String> coauthors) {
    db.update("""
        UPDATE trigger_def SET coauthor_ids=?::jsonb, revision=revision+1, updated_at=now() WHERE id=? AND domain_id=?
        """, JSON.valueToTree(coauthors == null ? List.of() : coauthors).toString(), id, domainId);
  }

  public void lifecycle(String id, String status, boolean enabled, String reviewer, boolean publish, Instant next) {
    db.update("""
        UPDATE trigger_def SET status=?,enabled=?,reviewed_by=?,version=version+?,next_run_at=?,
        pause_code=NULL,pause_message=NULL,revision=revision+1,updated_at=now() WHERE id=?
        """, status, enabled, reviewer, publish ? 1 : 0, timestamp(next), id);
  }

  public Run run(UUID id) {
    return db.query("SELECT * FROM trigger_run WHERE id=?", TaskStore::mapRun, id).stream().findFirst().orElse(null);
  }

  UUID reservePraxisHandle(ScheduleApplication.Execution execution) {
    String field = switch (execution.definition().activation().kind()) {
      case "workflow" -> "workflowRunId";
      case "agentMailbox" -> "agentMailboxItemId";
      default -> null;
    };
    if (field == null) return null;
    return db.queryForObject("""
        UPDATE trigger_run SET handle = COALESCE(handle, ?::jsonb) WHERE id = ?
        RETURNING (handle->>(?::text))::uuid
        """, UUID.class, object(field, UUID.randomUUID()).toString(), execution.runId(), field);
  }

  public java.util.Optional<Run> praxisRun(String domain, UUID praxisId, boolean mailbox) {
    return db.query("""
        SELECT * FROM trigger_run
        WHERE definition_snapshot#>>'{definition,targetKind}' IN ('workflow', 'agentMailbox')
          AND definition_snapshot->>'domainId' = ?
          AND COALESCE(handle->>'workflowRunId', handle->>'agentMailboxItemId') = ?
          AND handle->>(?::text) = ?
        """, TaskStore::mapRun, domain, praxisId.toString(), mailbox ? "agentMailboxItemId" : "workflowRunId",
        praxisId.toString()).stream().findFirst();
  }

  public List<Run> history(Trigger task, String owner, Instant before, UUID beforeId, int limit) {
    return db.query("""
        SELECT * FROM trigger_run WHERE task_id=? AND definition_snapshot->>'domainId'=?
        AND (definition_snapshot->>'executorId'=? OR (? AND definition_snapshot->>'executorId' IS NULL))
        AND (?::timestamptz IS NULL OR (started_at,id)<(?,?)) ORDER BY started_at DESC,id DESC LIMIT ?
        """, TaskStore::mapRun, task.id(), task.domain(), owner, owner.equals(task.creator()), timestamp(before), timestamp(before), beforeId, limit);
  }

  public UUID active(String id) {
    return db.queryForList("SELECT id FROM trigger_run WHERE task_id=? AND status IN ('queued','running') ORDER BY started_at,id", UUID.class, id)
        .stream().findFirst().orElse(null);
  }

  List<QueueCandidate> queued() {
    return db.query("""
        SELECT q.id,q.task_id,q.ordering_key,q.definition_snapshot
          FROM trigger_run q
          JOIN trigger_def t ON t.id=q.task_id
         WHERE q.status='queued' AND t.status='PUBLISHED' AND t.enabled
           AND t.pause_code IS NULL
         ORDER BY q.started_at,q.id FOR UPDATE OF q SKIP LOCKED
        """, (row, index) -> {
      Snapshot snapshot;
      try {
        snapshot = JSON.treeToValue(json(row, "definition_snapshot"), Snapshot.class);
      } catch (JsonProcessingException error) {
        throw new SQLException("Invalid queued execution snapshot", error);
      }
      Integer configured = snapshot.definition().source().maxConcurrency();
      return new QueueCandidate(row.getObject("id", UUID.class), row.getString("task_id"),
          row.getString("ordering_key"), configured == null ? 1 : configured);
    });
  }

  void lockQueuedTriggers() {
    db.queryForList("""
        SELECT t.id FROM trigger_def t
        WHERE t.status='PUBLISHED' AND t.enabled AND t.pause_code IS NULL
          AND t.id IN (SELECT q.task_id FROM trigger_run q WHERE q.status='queued')
        ORDER BY id FOR UPDATE
        """, String.class);
  }

  Map<String, Integer> runningCounts() {
    return db.query("""
        SELECT task_id,count(*)::integer AS running FROM trigger_run
        WHERE status='running' GROUP BY task_id
        """, rows -> {
      var counts = new HashMap<String, Integer>();
      while (rows.next()) counts.put(rows.getString("task_id"), rows.getInt("running"));
      return counts;
    });
  }

  Set<String> runningOrderingKeys() {
    return Set.copyOf(db.queryForList("""
        SELECT task_id || ':' || ordering_key FROM trigger_run
        WHERE status='running' AND ordering_key IS NOT NULL
        """, String.class));
  }

  boolean promote(UUID id) {
    return db.update("UPDATE trigger_run SET status='running' WHERE id=? AND status='queued'", id) == 1;
  }

  boolean cancel(UUID id) {
    return db.update("""
        UPDATE trigger_run
           SET status='cancelled',error_code=NULL,error_message=NULL,finished_at=now()
         WHERE id=? AND status IN ('queued','running')
        """, id) == 1;
  }

  record RunViews(String id, UUID active, UUID latestResult, JsonNode link, Run lastRun) {}

  Map<String, String> lastRunStatuses(List<String> ids) {
    if (ids.isEmpty()) return Map.of();
    return new NamedParameterJdbcTemplate(db).query("""
        SELECT t.id, last_run.status FROM trigger_def t
        CROSS JOIN LATERAL (SELECT status %s) last_run
        WHERE t.id IN (:ids)
        """.formatted(LAST_RUN_FOR_TASK), Map.of("ids", ids), rows -> {
          var statuses = new HashMap<String, String>();
          while (rows.next()) statuses.put(rows.getString("id"), rows.getString("status"));
          return statuses;
        });
  }

  List<RunViews> runViews(List<String> ids, String member) {
    if (ids.isEmpty()) return List.of();
    return new NamedParameterJdbcTemplate(db).query("""
        SELECT t.id AS definition_id, active.id AS active_id, result.id AS result_id, result.result_link AS owner_link, last_run.*
        FROM trigger_def t
        LEFT JOIN LATERAL (SELECT id FROM trigger_run WHERE task_id=t.id AND status IN ('queued','running')
          ORDER BY started_at,id LIMIT 1) active ON true
        LEFT JOIN LATERAL (SELECT * %s) last_run ON true
        LEFT JOIN LATERAL (SELECT id,result_link FROM trigger_run WHERE task_id=t.id AND result_link IS NOT NULL
          AND definition_snapshot->>'domainId'=t.domain_id AND definition_snapshot->>'executorId'=:member
          ORDER BY started_at DESC,id DESC LIMIT 1) result ON true
        WHERE t.id IN (:ids)
        """.formatted(LAST_RUN_FOR_TASK), Map.of("ids", ids, "member", member), (row, index) -> new RunViews(row.getString("definition_id"),
        row.getObject("active_id", UUID.class), row.getObject("result_id", UUID.class), json(row, "owner_link"),
        row.getString("id") == null ? null : mapRun(row, index)));
  }

  private static String snapshot(Trigger task, String executor, TaskDefinition definition) {
    return JSON.valueToTree(new Snapshot(task.domain(), task.creator(), definition, task.summary(),
        task.locale(), task.revision(), executor, task.version(), task.notifyEmailSetBy())).toString();
  }

  public Run admit(Trigger task, String executor, UUID id, String trigger, Instant scheduledAt) {
    return admit(task, executor, id, trigger, scheduledAt, task.definition());
  }

  public Run admit(Trigger task, String executor, UUID id, String trigger, Instant scheduledAt,
      TaskDefinition definition) {
    int rows = db.update("""
        INSERT INTO trigger_run(id,task_id,definition_snapshot,trigger,scheduled_at) VALUES(?,?,?::jsonb,?,?) ON CONFLICT DO NOTHING
        """, id, task.id(), snapshot(task, executor, definition), trigger, timestamp(scheduledAt));
    return rows == 1 ? run(id) : null;
  }

  /** Runs this trigger admitted during the last minute, whatever became of them. */
  public int admittedInLastMinute(String taskId) {
    return db.queryForObject(
        "SELECT count(*)::integer FROM trigger_run WHERE task_id=? AND started_at > now() - interval '1 minute'",
        Integer.class, taskId);
  }

  public Run admitEvent(Trigger task, String executor, UUID id, String trigger,
      TaskDefinition definition, String orderingKey) {
    int rows = db.update("""
        INSERT INTO trigger_run(id,task_id,definition_snapshot,trigger,status,ordering_key)
        VALUES(?,?,?::jsonb,?,'queued',?) ON CONFLICT DO NOTHING
        """, id, task.id(), snapshot(task, executor, definition), trigger, orderingKey);
    return rows == 1 ? run(id) : null;
  }

  public void skipped(Trigger task, Instant scheduledAt) {
    db.update("""
        INSERT INTO trigger_run(id,task_id,definition_snapshot,trigger,status,scheduled_at,finished_at,error_code,error_message)
        VALUES(?,?,?::jsonb,'schedule','skipped',?,now(),'prior_run_active','The previous execution is still running')
        """, UUID.randomUUID(), task.id(), snapshot(task, task.executor(), task.definition()), timestamp(scheduledAt));
  }

  public static UUID session(UUID runId) {
    return UUID.nameUUIDFromBytes(("platform-task-session:" + runId).getBytes(StandardCharsets.UTF_8));
  }

  public void deleteUser(String id) {
    if (Boolean.TRUE.equals(db.queryForObject("SELECT to_regclass('object_policy_grant') IS NOT NULL", Boolean.class))) {
      db.update("""
          DELETE FROM object_policy_grant g
          USING trigger_def t
          WHERE t.creator_id = ?
            AND g.domain_id = t.domain_id
            AND g.target_kind = 'TRIGGER'
            AND g.target_key = t.id
          """, id);
    }
    db.update("DELETE FROM trigger_def WHERE creator_id=?", id);
    db.update("DELETE FROM platform_task_credential WHERE creator_id=?", id);
  }
}
