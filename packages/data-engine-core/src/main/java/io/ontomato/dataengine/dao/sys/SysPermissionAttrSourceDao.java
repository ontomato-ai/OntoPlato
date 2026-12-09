package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysPermissionAttrSourceDao extends Dao<SysPermissionAttrSource, CSysPermissionAttrSource> {
    String insertStoredRow(SysPermissionAttrSource row);
}
