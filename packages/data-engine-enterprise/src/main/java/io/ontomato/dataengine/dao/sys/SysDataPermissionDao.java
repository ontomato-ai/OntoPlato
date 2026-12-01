package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysDataPermissionDao extends Dao<SysDataPermission, CSysDataPermission> {
    String insertStoredRow(SysDataPermission row);
}
