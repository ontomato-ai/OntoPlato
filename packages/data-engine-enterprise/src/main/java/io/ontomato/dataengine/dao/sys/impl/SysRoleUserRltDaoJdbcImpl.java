package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;

@Service
public class SysRoleUserRltDaoJdbcImpl extends AbsJdbcBaseDao<SysRoleUserRlt, CSysRoleUserRlt> implements SysRoleUserRltDao {

    public SysRoleUserRltDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }

    @Override
    public String insertStoredRow(SysRoleUserRlt row) {
        return insertStored(row);
    }
}
