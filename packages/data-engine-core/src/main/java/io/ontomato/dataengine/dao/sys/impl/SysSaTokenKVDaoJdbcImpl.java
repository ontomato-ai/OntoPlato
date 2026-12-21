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

    @Override
    public List<SysSaTokenKV> findTokenState(String mappingKey, String sessionKey, String activityKey) {
        return getJdbcTemplate().query(tableDesc.selectSql + " WHERE id IN (?, ?, ?)",
                (rs, index) -> new SysSaTokenKV(rs.getString("id"), rs.getString("val"), rs.getObject("timeout", Long.class)),
                mappingKey, sessionKey, activityKey);
    }

    @Override
    public List<String> searchUnexpiredKeys(String prefix, String keyword, int offset, int limit, boolean ascending, long now) {
        String direction = ascending ? "ASC" : "DESC";
        return getJdbcTemplate().queryForList("SELECT id FROM " + tableDesc.tableName
                + " WHERE (timeout = -1 OR timeout > ?) AND starts_with(id, ?) AND strpos(id, ?) > 0"
                + " ORDER BY id " + direction + " LIMIT ? OFFSET ?", String.class, now, prefix, keyword,
                limit == -1 ? null : Math.max(0, limit), Math.max(0, offset));
    }
}
