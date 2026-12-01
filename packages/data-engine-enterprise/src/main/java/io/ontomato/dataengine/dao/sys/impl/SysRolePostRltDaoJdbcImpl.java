package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;

@Service
public class SysRolePostRltDaoJdbcImpl extends AbsJdbcBaseDao<SysRolePostRlt, CSysRolePostRlt> implements SysRolePostRltDao {

    public SysRolePostRltDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }

    @Override
    public String insertStoredRow(SysRolePostRlt row) {
        return insertStored(row);
    }
}
