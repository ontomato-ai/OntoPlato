package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgMembershipDao;

@Service
public class SysOrgMembershipDaoJdbcImpl extends AbsJdbcBaseDao<SysOrgMembership, CSysOrgMembership>
        implements SysOrgMembershipDao {

    public SysOrgMembershipDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }
    @Override
    public String insertStoredRow(SysOrgMembership row) {
        return insertStored(row);
    }
}
