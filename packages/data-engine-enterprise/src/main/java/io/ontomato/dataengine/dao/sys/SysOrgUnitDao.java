package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysOrgUnitDao extends Dao<SysOrgUnit, CSysOrgUnit> {
    String insertStoredRow(SysOrgUnit row);
}
