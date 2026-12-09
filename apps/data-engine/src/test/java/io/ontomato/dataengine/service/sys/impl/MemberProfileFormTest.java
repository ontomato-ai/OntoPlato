package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dao.sys.SysApiKey;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttr;
import io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysDomainMembershipDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysUserDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysUserPermissionAttrDaoJdbcImpl;
import io.ontomato.dataengine.service.FormFields;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelRefusal;
import io.ontomato.dataengine.service.sys.panel.RoleGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import io.ontomato.dataengine.test.InMemoryDao;
import io.ontomato.dataengine.test.NoDerivedAttributes;
import java.util.List;
import java.util.UUID;
import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * The member form's optional profile fields saved through the owner and read back from the production user table
 * in an isolated H2 database: the account update writes only non-null columns, so what the owner hands it decides
 * whether a cleared field stays cleared.
 */
class MemberProfileFormTest {
    private static final String DOMAIN = "A";
    private static final List<String> OPTIONAL = List.of("email", "mobileNumber", "imsAdress", "notes");

    SysUserDao userDao;
    UserGovernancePanelSvc panel;

    @BeforeEach
    void database() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:member-profile-" + UUID.randomUUID() + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        for (Class<? extends io.ontomato.dataengine.core.bean.Entity> table : List.of(SysUser.class, SysDomainMembership.class, SysApiKey.class, SysUserPermissionAttr.class)) {
            jdbc.execute(io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao.get(table).ddl());
        }
        userDao = new SysUserDaoJdbcImpl(jdbc);
        SysDomainMembershipDao membershipDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        SysDomainDao domainDao = new InMemoryDao<>(List.of(new SysDomain(DOMAIN, DOMAIN, ""))).proxy(SysDomainDao.class);
        DomainMembershipSvc memberships = new DomainMembershipSvc(membershipDao, domainDao, userDao);
        RoleSvc roleSvc = mock(RoleSvc.class);
        UserSvcImpl users = new UserSvcImpl(userDao, roleSvc, new SysUserPermissionAttrDaoJdbcImpl(jdbc), null,
                memberships, membershipDao, new SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc,
                mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(),
                mock(io.ontomato.dataengine.schedules.TaskStore.class), NoDerivedAttributes.sources());
        panel = new UserGovernancePanelSvc(users, roleSvc, mock(UserPermissionSvc.class), mock(AuthorizationPolicies.class),
                mock(RoleGovernancePanelSvc.class), userDao, mock(SysRoleDao.class), domainDao, membershipDao, transactions);

        SysUser alice = DomainIdentityContractTest.account("alice");
        alice.setUserName("Alice");
        alice.setEmail("alice@corp.example");
        alice.setMobileNumber("13800000000");
        alice.setImsAdress("alice-im");
        alice.setNotes("on call");
        userDao.insert(alice);
        memberships.add("alice", DOMAIN, false);
    }

    private JSONObject submit(String field, String value) {
        return JSONObject.of("id", "alice", field, value, "submittedFields", List.of("/" + field));
    }

    @Test
    void clearingAnOptionalFieldReadsBackEmpty() {
        GovernancePanelCopy copy = GovernancePanelCopy.of("zh-CN");
        for (String field : OPTIONAL) {
            panel.save(DOMAIN, submit(field, ""), copy);

            JSONObject values = panel.form(DOMAIN, "alice", null, "viewer", copy).getJSONObject("values");
            assertEquals("", values.getString(field), field);
            assertFalse(panel.record(DOMAIN, "alice", copy).getJSONObject("fields").containsKey(field), field);
        }
        assertEquals("Alice", userDao.getById("alice").getUserName());
    }

    @Test
    void aMalformedEmailIsRefusedOnTheEmailFieldInTheReadersLanguage() {
        for (String lang : List.of("zh-CN", "en")) {
            GovernancePanelCopy copy = GovernancePanelCopy.of(lang);
            var refusal = assertThrows(GovernancePanelRefusal.class,
                    () -> panel.save(DOMAIN, submit("email", "not-an-email"), copy));

            assertEquals("USER_INVALID_INPUT", refusal.code());
            assertEquals(List.of(FormFields.error("/email", "invalid_format", copy.get("user.error.emailInvalid"))),
                    refusal.fieldErrors());
        }
        assertEquals("请填写有效的邮箱地址，例如 name@example.com。",
                GovernancePanelCopy.of("zh-CN").get("user.error.emailInvalid"));
        assertEquals("alice@corp.example", userDao.getById("alice").getEmail());

        panel.save(DOMAIN, submit("email", " bob@corp.example "), GovernancePanelCopy.of("en"));
        assertEquals("bob@corp.example", userDao.getById("alice").getEmail());
    }
}
