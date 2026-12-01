package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysRoleUserRltDao extends Dao<SysRoleUserRlt, CSysRoleUserRlt> {
    String insertStoredRow(SysRoleUserRlt row);
}
