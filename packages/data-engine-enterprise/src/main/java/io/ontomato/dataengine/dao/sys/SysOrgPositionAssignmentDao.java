package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysOrgPositionAssignmentDao extends Dao<SysOrgPositionAssignment, CSysOrgPositionAssignment> {
    String insertStoredRow(SysOrgPositionAssignment row);
}
