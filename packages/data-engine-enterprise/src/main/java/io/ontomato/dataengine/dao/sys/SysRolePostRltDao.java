package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysRolePostRltDao extends Dao<SysRolePostRlt, CSysRolePostRlt> {
    String insertStoredRow(SysRolePostRlt row);
}
