package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysOrgRoleGrantDao extends Dao<SysOrgRoleGrant, CSysOrgRoleGrant> {
    String insertStoredRow(SysOrgRoleGrant row);
}
