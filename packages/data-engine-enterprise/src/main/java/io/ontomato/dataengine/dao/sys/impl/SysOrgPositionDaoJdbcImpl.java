package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionDao;

@Service
public class SysOrgPositionDaoJdbcImpl extends AbsJdbcBaseDao<SysOrgPosition, CSysOrgPosition>
        implements SysOrgPositionDao {

    public SysOrgPositionDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }
    @Override
    public String insertStoredRow(SysOrgPosition row) {
        return insertStored(row);
    }
}
