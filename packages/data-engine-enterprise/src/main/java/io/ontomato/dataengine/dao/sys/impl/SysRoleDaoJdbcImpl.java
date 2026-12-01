package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;

@Service
public class SysRoleDaoJdbcImpl extends AbsJdbcBaseDao<SysRole, CSysRole> implements SysRoleDao {

    private final JdbcTemplate db;

    public SysRoleDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
        this.db = jdbcTemplate;
    }

    @Override
    public long countInDomain(String domainId) {
        return db.queryForObject("SELECT COUNT(*) FROM sys_role WHERE domain_id = ?", Long.class, domainId);
    }

    @Override
    public String insertStoredRow(SysRole row) {
        return insertStored(row);
    }

    @Override
    public String updateStoredRow(SysRole row) {
        return updateStored(row);
    }
}
