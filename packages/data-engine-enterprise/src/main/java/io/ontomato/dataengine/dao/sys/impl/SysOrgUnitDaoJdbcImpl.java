package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysOrgUnitDao;

@Service
public class SysOrgUnitDaoJdbcImpl extends AbsJdbcBaseDao<SysOrgUnit, CSysOrgUnit>
        implements SysOrgUnitDao {

    public SysOrgUnitDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }
    @Override
    public String insertStoredRow(SysOrgUnit row) {
        return insertStored(row);
    }
}
