package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.dao.sys.SysDomain;

/**
 * Persistence boundary for domain deletion's seal-then-delete steps.
 * Production uses {@link JdbcDomainDataCleaner} driven by {@code DomainDataTable};
 * pure in-memory contract fixtures may supply an in-memory implementation.
 */
public interface DomainDataCleaner {
    /**
     * Transaction 1: locks the domain row (returns {@code null} when absent) and immediately seals
     * incoming access (memberships, triggers, runtime grants, credentials, and open governance/agent windows).
     */
    SysDomain sealDomain(String domainId);

    /**
     * Transaction 2: deletes all domain-owned rows using the single-source inventory, drops dynamic
     * vector tables, deletes {@code sys_domain}, appends {@code domain.deleted} to {@code sys_platform_event},
     * and records pending post-commit cleanup work.
     */
    void deleteDomainAtomically(String domainId, String domainName, String actorId, String actorLoginCode);
}
