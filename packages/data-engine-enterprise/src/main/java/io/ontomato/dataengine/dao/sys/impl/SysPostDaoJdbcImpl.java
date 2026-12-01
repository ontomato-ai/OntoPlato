package io.ontomato.dataengine.dao.sys.impl;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;

@Service
public class SysPostDaoJdbcImpl extends AbsJdbcBaseDao<SysPost, CSysPost> implements SysPostDao {

    public SysPostDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }

    @Override
    public String insertStoredRow(SysPost row) {
        return insertStored(row);
    }

    @Override
    public String updateStoredRow(SysPost row) {
        return updateStored(row);
    }
}
