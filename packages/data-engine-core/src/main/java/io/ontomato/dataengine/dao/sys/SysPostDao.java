package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysPostDao extends Dao<SysPost, CSysPost> {
    String insertStoredRow(SysPost row);
    String updateStoredRow(SysPost row);
}
