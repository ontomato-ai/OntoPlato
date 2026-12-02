package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;

@Service
public class SysDataPermissionDaoJdbcImpl extends AbsJdbcBaseDao<SysDataPermission, CSysDataPermission> implements SysDataPermissionDao {

    public SysDataPermissionDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }

    @Override
    public String insertStoredRow(SysDataPermission row) {
        return insertStored(row);
    }
}
