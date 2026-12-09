package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysPermissionAttrSource;
import io.ontomato.dataengine.dao.sys.SysPermissionAttrSource;
import io.ontomato.dataengine.dao.sys.SysPermissionAttrSourceDao;

@Service
public class SysPermissionAttrSourceDaoJdbcImpl
        extends AbsJdbcBaseDao<SysPermissionAttrSource, CSysPermissionAttrSource>
        implements SysPermissionAttrSourceDao {

    public SysPermissionAttrSourceDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }

    @Override
    public String insertStoredRow(SysPermissionAttrSource row) {
        return insertStored(row);
    }
}
