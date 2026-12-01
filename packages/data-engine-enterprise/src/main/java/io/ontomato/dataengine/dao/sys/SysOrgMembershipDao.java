package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.db.Dao;

public interface SysOrgMembershipDao extends Dao<SysOrgMembership, CSysOrgMembership> {
    String insertStoredRow(SysOrgMembership row);
}
