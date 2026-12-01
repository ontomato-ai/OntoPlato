package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysUserPermissionAttr;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttr;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttrDao;

@Service
public class SysUserPermissionAttrDaoJdbcImpl
        extends AbsJdbcBaseDao<SysUserPermissionAttr, CSysUserPermissionAttr>
        implements SysUserPermissionAttrDao {

    public SysUserPermissionAttrDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }

    @Override
    public String insertStoredRow(SysUserPermissionAttr row) {
        return insertStored(row);
    }
}
