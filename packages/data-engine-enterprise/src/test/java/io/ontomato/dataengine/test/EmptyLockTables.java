package io.ontomato.dataengine.test;

import java.util.UUID;

import org.h2.jdbcx.JdbcDataSource;
import org.springframework.jdbc.core.JdbcTemplate;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;

/**
 * Copies of the tables organization writes lock, for services whose data lives in in-memory DAO doubles: only
 * the domain rows exist, the other row locks find nothing, and the in-memory data stays the only state.
 */
public final class EmptyLockTables {

    private EmptyLockTables() {}

    public static JdbcTemplate jdbcTemplate() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:locks-" + UUID.randomUUID() + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        jdbc.execute(AbsJdbcBaseDao.get(SysDomainMembership.class).ddl());
        jdbc.execute(AbsJdbcBaseDao.get(SysOrgPosition.class).ddl());
        jdbc.execute(AbsJdbcBaseDao.get(SysOrgUnit.class).ddl());
        // Organization tree changes lock their domain row, which must exist as it does in the system database.
        jdbc.execute(AbsJdbcBaseDao.get(SysDomain.class).ddl());
        jdbc.update("INSERT INTO sys_domain (id, name) VALUES ('A', 'A'), ('B', 'B')");
        return jdbc;
    }
}
