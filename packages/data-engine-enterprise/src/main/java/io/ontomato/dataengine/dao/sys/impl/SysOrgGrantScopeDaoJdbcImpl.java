package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScopeDao;

@Service
public class SysOrgGrantScopeDaoJdbcImpl extends AbsJdbcBaseDao<SysOrgGrantScope, CSysOrgGrantScope>
        implements SysOrgGrantScopeDao {

    public SysOrgGrantScopeDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }
    @Override
    public String insertStoredRow(SysOrgGrantScope row) {
        return insertStored(row);
    }
}
