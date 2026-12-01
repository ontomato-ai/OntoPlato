package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysUserPermissionAttrDao extends Dao<SysUserPermissionAttr, CSysUserPermissionAttr> {
    String insertStoredRow(SysUserPermissionAttr row);
}
