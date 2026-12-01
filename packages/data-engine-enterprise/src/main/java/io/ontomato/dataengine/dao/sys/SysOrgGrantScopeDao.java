package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysOrgGrantScopeDao extends Dao<SysOrgGrantScope, CSysOrgGrantScope> {
    String insertStoredRow(SysOrgGrantScope row);
}
