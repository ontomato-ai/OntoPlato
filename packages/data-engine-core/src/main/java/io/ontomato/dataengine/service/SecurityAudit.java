package io.ontomato.dataengine.service;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.UUID;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.logging.ServiceLogContext;
import io.ontomato.dataengine.service.sys.impl.LoginProtection;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component
public class SecurityAudit {
    private final AuditLogDao audit;
    private final LoginProtection protection;
    private final boolean enabled;
    private final SecurityAuditJobs jobs;
    private final TransactionTemplate transactions;

    public boolean enabled() { return enabled; }

    public SecurityAudit(AuditLogDao audit, LoginProtection protection, SecurityAuditJobs jobs, TransactionTemplate transactions,
            @Value("${ONTOMATO_SECURITY_AUDIT_ENABLED:false}") boolean enabled) {
        this.audit = audit;
        this.protection = protection;
        this.enabled = enabled;
        this.jobs = jobs;
        this.transactions = transactions;
    }

    public void record(HttpServletRequest request, String event, boolean succeeded,
            String actorId, String domainId, String targetId) {
        if (!enabled) return;
        AuditLog entry = new AuditLog();
        entry.setId(UUID.randomUUID().toString());
        entry.setBussiness("SECURITY");
        entry.setByAi(false);
        entry.setUserId(actorId);
        entry.setOperation(event);
        entry.setOperateTime(System.currentTimeMillis());
        entry.setDescription(succeeded ? "success" : "denied");
        var evidence = new LinkedHashMap<String, String>();
        evidence.put("result", entry.getDescription());
        evidence.put("severity", succeeded ? "info" : "warning");
        evidence.put("sourceAddress", protection.clientAddress(request));
        evidence.put("correlationId", ServiceLogContext.capture().get("correlationId"));
        evidence.put("targetId", targetId);
        entry.setParamter(JSON.toJSONString(evidence));
        try {
            if (jobs.alertsEnabled() && "password_sign_in_throttled".equals(event)) {
                transactions.executeWithoutResult(status -> {
                    audit.save(entry, domainId);
                    jobs.enqueue(entry.getId());
                });
            } else {
                audit.save(entry, domainId);
            }
        } catch (RuntimeException failure) {
            // Keep an independent record of the event when the database audit writer is unavailable.
            log.warn("Security audit fallback eventId={} event={} result={} actorId={} domainId={} evidence={}",
                    entry.getId(), event, entry.getDescription(), actorId, domainId, entry.getParamter());
        }
    }

    public List<AuditLog> recentGlobalEvents(Long before, String beforeId, Integer limit) {
        io.ontomato.dataengine.service.sys.UserSvc.requireSuperAdmin();
        return audit.recentGlobalSecurityEvents(before == null ? Long.MAX_VALUE : before, beforeId == null ? "" : beforeId,
                limit == null ? 50 : Math.max(1, Math.min(100, limit)));
    }
}
