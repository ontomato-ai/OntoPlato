package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrantDao;

@Service
public class SysOrgRoleGrantDaoJdbcImpl extends AbsJdbcBaseDao<SysOrgRoleGrant, CSysOrgRoleGrant>
        implements SysOrgRoleGrantDao {

    public SysOrgRoleGrantDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }
    @Override
    public String insertStoredRow(SysOrgRoleGrant row) {
        return insertStored(row);
    }
}
