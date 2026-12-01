package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysRoleDao extends Dao<SysRole, CSysRole> {
    String insertStoredRow(SysRole row);
    String updateStoredRow(SysRole row);
    long countInDomain(String domainId);
}
