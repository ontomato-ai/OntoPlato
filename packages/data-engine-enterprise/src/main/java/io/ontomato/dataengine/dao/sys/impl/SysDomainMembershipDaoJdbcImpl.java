package io.ontomato.dataengine.dao.sys.impl;

import java.util.HashMap;
import java.util.Map;
import java.util.Set;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;

@Service
public class SysDomainMembershipDaoJdbcImpl extends AbsJdbcBaseDao<SysDomainMembership, CSysDomainMembership>
        implements SysDomainMembershipDao {

    private final JdbcTemplate db;

    public SysDomainMembershipDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
        this.db = jdbcTemplate;
    }

    @Override
    public long countMembersWithAccount(String domainId) {
        return countMembersWithAccount(domainId, false);
    }

    @Override
    public long countMembersWithAccount(String domainId, boolean activeOnly) {
        return db.queryForObject("""
                SELECT COUNT(DISTINCT u.id)
                FROM sys_domain_membership m JOIN sys_user u ON u.id = m.user_id
                WHERE m.domain_id = ? AND (NOT ? OR u.active = 1)
                """, Long.class, domainId, activeOnly);
    }

    @Override
    public Map<String, String> displayNames(String domainId, Set<String> userIds) {
        return db.query("""
                SELECT u.id, u.user_name, u.login_code
                FROM sys_domain_membership m JOIN sys_user u ON u.id = m.user_id
                WHERE m.domain_id = ? AND u.id = ANY (?)
                """, statement -> {
            statement.setString(1, domainId);
            statement.setArray(2, statement.getConnection().createArrayOf("varchar", userIds.toArray()));
        }, rows -> {
            Map<String, String> names = new HashMap<>();
            while (rows.next()) {
                String userName = rows.getString("user_name");
                names.put(rows.getString("id"), userName == null || userName.isBlank()
                        ? rows.getString("login_code") : userName);
            }
            return names;
        });
    }
}
