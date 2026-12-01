package io.ontomato.dataengine.dao.sys.impl;

import java.util.List;

import org.springframework.jdbc.core.BeanPropertyRowMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.CSysSaTokenKV;
import io.ontomato.dataengine.dao.sys.SysSaTokenKV;
import io.ontomato.dataengine.dao.sys.SysSaTokenKVDao;

@Service
public class SysSaTokenKVDaoJdbcImpl extends AbsJdbcBaseDao<SysSaTokenKV, CSysSaTokenKV> implements SysSaTokenKVDao {

    public SysSaTokenKVDaoJdbcImpl(JdbcTemplate jdbcTemplate) {
        super(jdbcTemplate);
    }

    @Override
    public List<SysSaTokenKV> findUnexpired(long now) {
        return getJdbcTemplate().query(tableDesc.selectSql + " WHERE timeout = -1 OR timeout > ?",
                new BeanPropertyRowMapper<>(SysSaTokenKV.class), now);
    }

}
