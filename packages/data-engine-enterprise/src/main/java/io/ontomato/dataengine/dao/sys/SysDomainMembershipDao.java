package io.ontomato.dataengine.dao.sys;

import java.util.Map;
import java.util.Set;

import io.ontomato.dataengine.core.db.Dao;

public interface SysDomainMembershipDao extends Dao<SysDomainMembership, CSysDomainMembership> {
    long countMembersWithAccount(String domainId);

    long countMembersWithAccount(String domainId, boolean activeOnly);

    Map<String, String> displayNames(String domainId, Set<String> userIds);
}
