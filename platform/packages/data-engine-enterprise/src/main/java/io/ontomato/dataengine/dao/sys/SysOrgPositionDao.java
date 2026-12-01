package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysOrgPositionDao extends Dao<SysOrgPosition, CSysOrgPosition> {
    String insertStoredRow(SysOrgPosition row);
}
