package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignmentDao;

@Service
public class SysOrgPositionAssignmentDaoJdbcImpl
        extends AbsJdbcBaseDao<SysOrgPositionAssignment, CSysOrgPositionAssignment>
        implements SysOrgPositionAssignmentDao {

    public SysOrgPositionAssignmentDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }
    @Override
    public String insertStoredRow(SysOrgPositionAssignment row) {
        return insertStored(row);
    }
}
