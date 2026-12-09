package io.ontomato.dataengine.upgrade;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.SysApiKey;
import io.ontomato.dataengine.core.utils.AuthCryptoTestSupport;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysDomainDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysDomainMembershipDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysUserDaoJdbcImpl;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.UserSvcImpl;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.test.PostgresTestDatabase;

/** The single Key a membership held before 5.0 keeps working from the Key table, and the old column is gone. */
class ApiKeyTableMigrationPostgresTest {
    private final PostgresTestDatabase database = new PostgresTestDatabase();
    private JdbcTemplate jdbc;

    @BeforeEach
    void open() {
        jdbc = database.open();
        jdbc.execute(AbsJdbcBaseDao.get(SysDomainMembership.class).ddl());
        jdbc.execute(AbsJdbcBaseDao.get(SysApiKey.class).ddl());
    }

    @AfterEach
    void close() {
        database.close();
    }

    @Test
    void movesEveryIssuedKeyAndDropsTheColumn() {
        AuthCryptoTestSupport.installEphemeral();
        String legacy = ApiKeyUtil.hashApiKey("ak_legacy");
        jdbc.execute(AbsJdbcBaseDao.get(SysUser.class).ddl());
        jdbc.execute(AbsJdbcBaseDao.get(SysDomain.class).ddl());
        jdbc.update("INSERT INTO sys_user (id, login_code, user_name, active, enable) VALUES ('alice', 'alice', 'Alice', 1, 1)");
        jdbc.update("INSERT INTO sys_domain (id, name) VALUES ('A', 'A')");
        jdbc.execute("ALTER TABLE sys_domain_membership ADD COLUMN api_key_hash VARCHAR(255)");
        jdbc.update("""
                INSERT INTO sys_domain_membership (id, user_id, domain_id, is_admin, api_key_hash, internal_api_key_hash)
                VALUES ('m1', 'alice', 'A', 0, ?, 'internal-a'), ('m2', 'bob', 'A', 0, '', NULL),
                       ('m3', 'carol', 'B', 0, NULL, NULL)
                """, legacy);

        new ApiKeyTableMigration(jdbc).run();

        assertEquals("alice/A/API Key", jdbc.queryForObject(
                "SELECT user_id || '/' || domain_id || '/' || name FROM sys_api_key", String.class));
        assertFalse(jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
                    AND table_name = 'sys_domain_membership' AND column_name = 'api_key_hash')
                """, Boolean.class));
        assertEquals("internal-a", jdbc.queryForObject(
                "SELECT internal_api_key_hash FROM sys_domain_membership WHERE id = 'm1'", String.class));

        // The Key issued before the upgrade still authenticates its member.
        var users = new SysUserDaoJdbcImpl(jdbc);
        var membershipDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        var userSvc = new UserSvcImpl(users, null, null, null,
                new DomainMembershipSvc(membershipDao, new SysDomainDaoJdbcImpl(jdbc), users), membershipDao,
                new SysApiKeyDaoJdbcImpl(jdbc), null, jdbc, null, null, null, null);
        var member = userSvc.getUserByApiKeyHash(legacy);
        assertEquals("alice", member.getId());
        assertEquals("A", member.getDomainId());
    }

    @Test
    void aDatabaseCreatedWithoutTheColumnStillRefusesASecondKeyWithTheSameHash() {
        new ApiKeyTableMigration(jdbc).run();
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM sys_api_key", Integer.class));
        jdbc.update("INSERT INTO sys_api_key (id, user_id, domain_id, name, key_hash) VALUES ('k1', 'alice', 'A', 'x', 'h')");
        assertThrows(RuntimeException.class, () -> jdbc.update(
                "INSERT INTO sys_api_key (id, user_id, domain_id, name, key_hash) VALUES ('k2', 'bob', 'A', 'y', 'h')"));
    }
}
