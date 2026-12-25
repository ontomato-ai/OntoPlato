package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.agent.AgentExecutionAccess;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Retries durable archive intents as their original actor, never with an administrative credential. */
@Component
final class OpportunityArchiveRecovery {
    private static final Logger LOG = LoggerFactory.getLogger(OpportunityArchiveRecovery.class);
    private final JdbcTemplate jdbc;
    private final EpistemeActions archives;
    private final EpistemeAuthority authority;
    private final EpistemeSchema schema;
    private final AgentExecutionAccess members;
    private final ActionService definitions;
    private final ActionAuthorization authorization;
    private final OntologyQueryService queries;
    private final String configuration;
    private ScheduledExecutorService worker;

    OpportunityArchiveRecovery(JdbcTemplate jdbc, EpistemeActions archives, EpistemeAuthority authority,
            EpistemeSchema schema, AgentExecutionAccess members, ActionService definitions,
            ActionAuthorization authorization, OntologyQueryService queries,
            @Value("${ONTOMATO_OPPORTUNITY_ARCHIVE_CONFIG:}") String configuration) {
        this.jdbc = jdbc; this.archives = archives; this.authority = authority; this.schema = schema;
        this.members = members; this.definitions = definitions; this.authorization = authorization;
        this.queries = queries; this.configuration = configuration;
    }

    @PostConstruct void start() {
        if (configuration.isBlank() || JSONObject.parseObject(configuration).isEmpty()) return;
        worker = Executors.newSingleThreadScheduledExecutor(Thread.ofPlatform().daemon().name("opportunity-archive-recovery").factory());
        worker.scheduleWithFixedDelay(this::retry, 30, 30, TimeUnit.SECONDS);
    }

    @PreDestroy void close() {
        if (worker != null) worker.shutdownNow();
    }

    private void retry() {
        var config = JSONObject.parseObject(configuration);
        for (String domain : config.keySet()) {
            try {
                if (schema.isInstalled(domain)) recoverDomain(domain, config.getJSONObject(domain));
            } catch (RuntimeException failure) {
                LOG.warn("Opportunity archive recovery could not poll a configured domain: {}", failure.getClass().getSimpleName());
            }
        }
    }

    void recoverDomain(String domain, JSONObject config) {
        String table = EpistemeSchema.table(domain, "episteme_opportunity_history_outbox");
        var rows = jdbc.queryForList("SELECT id,user_id,object_id,payload,attempts FROM " + table
            + " WHERE state='pending' AND attempts<12 AND updated_at < now() - "
            + "make_interval(secs => LEAST(3600, 30 * power(2, attempts))) ORDER BY created_at,id LIMIT 8");
        for (var row : rows) {
            try {
                var body = JSONObject.parseObject(String.valueOf(row.get("payload")));
                String id = String.valueOf(row.get("object_id"));
                String actionId = body.getString("origin_action_id");
                boolean create = body.getBooleanValue("ensure_only");
                if (actionId == null || !id.equals(body.getString("object_id"))
                        || !actionId.equals(config.getString(create ? "createActionId" : "updateActionId"))
                        || config.getString("spaceId") == null || !config.getString("spaceId").equals(body.getString("space_id")))
                    throw new IllegalStateException("Archive recovery configuration changed");
                var actor = members.requireMember(domain, String.valueOf(row.get("user_id")));
                var action = definitions.queryById(actionId);
                if (action == null || !domain.equals(action.getDomainId()) || !Action.STATUS_PUBLISHED.equals(action.getStatus())
                        || (create ? action.getTarget() != null : action.getTarget() == null || !"opportunity".equals(action.getTarget().className())))
                    throw new IllegalStateException("Archive recovery Action is unavailable");
                var admission = authorization.requireExecution(authorization.subject(actor), action, new Standalone(), ExecutionTarget.LIVE);
                if (!admission.unrestricted() && !queries.actionTargetExists(action.getTarget(), id, admission, authority.access(actor)))
                    throw new IllegalStateException("Archive recovery target is outside the original actor scope");
                body.put("phase", "commit");
                archives.appendAttributeHistory(actor, body, "zh-CN");
            } catch (RuntimeException failure) {
                // The writer may already have advanced the attempt. Never count a failed call twice.
                jdbc.update("UPDATE " + table + " SET attempts=attempts+1,last_error=?,updated_at=now()"
                    + " WHERE id=? AND state='pending' AND attempts=?", failure.getClass().getSimpleName(), row.get("id"), row.get("attempts"));
            }
        }
    }
}
