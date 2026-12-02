package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.PraxisDomainProvisioner;
import jakarta.annotation.PostConstruct;
import java.time.Clock;
import java.util.List;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

/**
 * Durable post-commit cleanup queue for non-transactional domain deletion side effects:
 * Praxis domain deactivation and on-disk vector resource directory removal.
 *
 * <p>Uses the same bounded batch, time budget, and per-domain exponential backoff pattern as
 * {@code AgentChannelChanges}: domain deletion itself commits cleanly while transient
 * external or filesystem failures converge automatically on subsequent recovery ticks.</p>
 */
@Service
@DependsOn("jdbcInitDb")
public class DomainDeletionCleanupRecovery {
    public static final String TABLE = "sys_domain_cleanup_pending";
    static final int DEFAULT_BATCH_LIMIT = 10;
    static final long DEFAULT_BATCH_BUDGET_MS = 3_000L;
    static final long DEFAULT_INITIAL_BACKOFF_MS = 2_000L;
    static final long DEFAULT_MAX_BACKOFF_MS = 30_000L;
    static final long DEFAULT_ERROR_ESCALATION_MS = 180_000L;

    private static final Logger LOG = LoggerFactory.getLogger(DomainDeletionCleanupRecovery.class);

    private record RetryState(int failures, long firstFailedAtMillis, long nextRetryAtMillis, boolean escalated) {}

    private record PendingRow(String domainId, boolean praxisPending, boolean vectorFilesPending) {}

    private final JdbcTemplate jdbc;
    private final VectorResourceDao vectorResourceDao;
    private final PraxisDomainProvisioner praxisDomainProvisioner;
    private final Clock clock;
    private final int batchLimit;
    private final long batchBudgetMs;
    private final long initialBackoffMs;
    private final long maxBackoffMs;
    private final long errorEscalationMs;
    private final ConcurrentHashMap<String, RetryState> retryStates = new ConcurrentHashMap<>();

    @Autowired
    public DomainDeletionCleanupRecovery(
            JdbcTemplate jdbc,
            @Autowired(required = false) VectorResourceDao vectorResourceDao,
            @Autowired(required = false) PraxisDomainProvisioner praxisDomainProvisioner) {
        this(jdbc, vectorResourceDao, praxisDomainProvisioner, Clock.systemUTC(),
                DEFAULT_BATCH_LIMIT, DEFAULT_BATCH_BUDGET_MS, DEFAULT_INITIAL_BACKOFF_MS,
                DEFAULT_MAX_BACKOFF_MS, DEFAULT_ERROR_ESCALATION_MS);
    }

    DomainDeletionCleanupRecovery(
            JdbcTemplate jdbc,
            VectorResourceDao vectorResourceDao,
            PraxisDomainProvisioner praxisDomainProvisioner,
            Clock clock,
            int batchLimit,
            long batchBudgetMs,
            long initialBackoffMs,
            long maxBackoffMs,
            long errorEscalationMs) {
        this.jdbc = jdbc;
        this.vectorResourceDao = vectorResourceDao;
        this.praxisDomainProvisioner = praxisDomainProvisioner;
        this.clock = clock;
        this.batchLimit = batchLimit;
        this.batchBudgetMs = batchBudgetMs;
        this.initialBackoffMs = initialBackoffMs;
        this.maxBackoffMs = maxBackoffMs;
        this.errorEscalationMs = errorEscalationMs;
    }

    @PostConstruct
    public void initialize() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_domain_cleanup_pending (
                    domain_id text PRIMARY KEY,
                    praxis_pending boolean NOT NULL DEFAULT true,
                    vector_files_pending boolean NOT NULL DEFAULT true,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    updated_at timestamptz NOT NULL DEFAULT now()
                )
                """);
    }

    /** Persists pending post-commit work inside the domain deletion transaction. */
    public void recordPending(String domainId) {
        jdbc.update("""
                INSERT INTO sys_domain_cleanup_pending(domain_id, praxis_pending, vector_files_pending)
                VALUES (?, true, true)
                ON CONFLICT (domain_id) DO UPDATE
                SET praxis_pending = true, vector_files_pending = true, updated_at = now()
                """, domainId);
    }

    /** Fast-path attempt right after commit; never throws back to the domain delete caller. */
    public void tryCleanFastPath(String domainId) {
        try {
            processOne(new PendingRow(domainId, true, true));
        } catch (Exception failure) {
            LOG.warn("Fast-path post-commit domain cleanup deferred for {}: {}", domainId, failure.getMessage());
        }
    }

    @Scheduled(fixedDelay = 30_000)
    public void processPending() {
        List<PendingRow> pending;
        try {
            pending = jdbc.query(
                    "SELECT domain_id, praxis_pending, vector_files_pending FROM sys_domain_cleanup_pending "
                            + "WHERE praxis_pending OR vector_files_pending ORDER BY created_at, domain_id",
                    (rs, rowNum) -> new PendingRow(
                            rs.getString("domain_id"),
                            rs.getBoolean("praxis_pending"),
                            rs.getBoolean("vector_files_pending")));
        } catch (Exception failure) {
            LOG.warn("Failed to scan pending domain deletion cleanup rows", failure);
            return;
        }
        if (pending.isEmpty()) {
            retryStates.clear();
            return;
        }
        long started = clock.millis();
        int attempted = 0;
        for (PendingRow row : pending) {
            if (attempted >= batchLimit || clock.millis() - started >= batchBudgetMs) break;
            RetryState state = retryStates.get(row.domainId());
            if (state != null && clock.millis() < state.nextRetryAtMillis()) continue;
            attempted++;
            processOne(row);
        }
    }

    private void processOne(PendingRow row) {
        boolean praxisPending = row.praxisPending();
        boolean vectorPending = row.vectorFilesPending();
        Exception failure = null;

        if (vectorPending) {
            try {
                if (vectorResourceDao != null) {
                    vectorResourceDao.deleteDomainDirectories(row.domainId());
                }
                jdbc.update(
                        "UPDATE sys_domain_cleanup_pending SET vector_files_pending = false, updated_at = now() WHERE domain_id = ?",
                        row.domainId());
                vectorPending = false;
            } catch (Exception error) {
                failure = error;
            }
        }

        if (praxisPending) {
            try {
                if (praxisDomainProvisioner != null) {
                    praxisDomainProvisioner.deprovision(row.domainId());
                }
                jdbc.update(
                        "UPDATE sys_domain_cleanup_pending SET praxis_pending = false, updated_at = now() WHERE domain_id = ?",
                        row.domainId());
                praxisPending = false;
            } catch (Exception error) {
                if (failure == null) failure = error;
            }
        }

        if (!praxisPending && !vectorPending) {
            jdbc.update(
                    "DELETE FROM sys_domain_cleanup_pending WHERE domain_id = ? AND NOT praxis_pending AND NOT vector_files_pending",
                    row.domainId());
            RetryState previous = retryStates.remove(row.domainId());
            if (previous != null) {
                LOG.info("Post-commit domain cleanup recovered for {} after {} failed attempt(s)",
                        row.domainId(), previous.failures());
            }
            return;
        }

        if (failure != null) {
            recordFailure(row.domainId(), failure);
        }
    }

    private void recordFailure(String domainId, Exception failure) {
        long now = clock.millis();
        RetryState next = retryStates.compute(domainId, (key, previous) -> {
            int failures = previous == null ? 1 : previous.failures() + 1;
            long firstFailed = previous == null ? now : previous.firstFailedAtMillis();
            long delay = Math.min(maxBackoffMs, initialBackoffMs << Math.min(failures - 1, 10));
            boolean escalated = (previous != null && previous.escalated()) || (now - firstFailed >= errorEscalationMs);
            return new RetryState(failures, firstFailed, now + delay, escalated);
        });
        if (next.failures() == 1) {
            LOG.warn("Post-commit domain cleanup failed for {}; will retry with backoff: {}",
                    domainId, failure.getMessage());
        } else if (next.escalated()) {
            LOG.error("Post-commit domain cleanup for {} still failing after {} attempt(s): {}",
                    domainId, next.failures(), failure.getMessage());
        }
    }
}
