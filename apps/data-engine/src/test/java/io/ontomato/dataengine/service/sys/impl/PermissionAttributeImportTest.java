package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.support.TransactionTemplate;

import io.ontomato.dataengine.controller.sys.UserController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.SysDomainMembershipDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysUserPermissionAttrDaoJdbcImpl;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeCatalog;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeImport;
import io.ontomato.dataengine.test.InMemoryDao;
import io.ontomato.dataengine.util.SpringBeanUtil;

/**
 * Importing custom permission attributes over the production attribute and membership tables in an isolated H2
 * database (PostgreSQL mode) with a real transaction manager. Roles and organization services are absent, so any
 * call into them would fail the test.
 */
class PermissionAttributeImportTest {

    JdbcTemplate jdbc;
    TransactionTemplate transactions;
    final InMemoryDao<SysUser> users = new InMemoryDao<>(List.of());
    DomainMembershipSvc memberships;
    SysDomainMembershipDao membershipDao;

    @BeforeEach
    void database() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:attr-" + UUID.randomUUID() + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        jdbc = new JdbcTemplate(dataSource);
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        jdbc.execute(io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao.get(SysDomainMembership.class).ddl());
        jdbc.execute(io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao.get(io.ontomato.dataengine.dao.sys.SysApiKey.class).ddl());
        jdbc.execute(io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao.get(SysUserPermissionAttr.class).ddl());
        membershipDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        memberships = new DomainMembershipSvc(membershipDao,
                new InMemoryDao<>(List.of(new SysDomain("A", "A", ""), new SysDomain("B", "B", ""))).proxy(SysDomainDao.class),
                users.proxy(SysUserDao.class));
        for (String user : List.of("u1", "u2", "onlyB")) {
            SysUser account = DomainIdentityContractTest.account(user);
            account.setEmail(user + "@corp.example");
            users.records().add(account);
            memberships.add(user, "onlyB".equals(user) ? "B" : "A", false);
        }
    }

    UserSvcImpl service(SysUserPermissionAttrDao attrs) {
        return new UserSvcImpl(users.proxy(SysUserDao.class), null, attrs, null, memberships, membershipDao, new io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc,
                org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(), org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), io.ontomato.dataengine.test.NoDerivedAttributes.sources());
    }

    UserSvcImpl service() {
        return service(new SysUserPermissionAttrDaoJdbcImpl(jdbc));
    }

    Map<String, List<String>> attributes(String userId, String domainId) {
        return service().getPermissionAttributes(Set.of(userId), domainId).getOrDefault(userId, Map.of());
    }

    @SuppressWarnings("unchecked")
    static PermissionAttributeImport item(String userId, Object... pairs) {
        Map<String, List<String>> attributes = new HashMap<>();
        for (int i = 0; i < pairs.length; i += 2) attributes.put((String) pairs[i], (List<String>) pairs[i + 1]);
        return new PermissionAttributeImport(userId, attributes);
    }

    @Test
    void replacesOnlyTheGivenKeysAndClearsAKeyGivenAnEmptyList() {
        UserSvcImpl svc = service();
        svc.replacePermissionAttributes("u1", Map.of("region", List.of("east"), "code", List.of("E1"),
                "level", List.of("x")), "A");
        SysUser before = users.records().get(0);
        String profile = before.toString();

        int updated = svc.importPermissionAttributes(List.of(
                item("u1", "region", List.of(" north ", "north", "south", ""), "level", List.of()),
                item("u2", "code", List.of("E2"))), "A");

        assertEquals(2, updated);
        assertEquals(Map.of("region", List.of("north", "south"), "code", List.of("E1")), attributes("u1", "A"));
        assertEquals(Map.of("code", List.of("E2")), attributes("u2", "A"));
        assertEquals(profile, users.records().get(0).toString(), "account profile untouched");
    }

    @Test
    void anInvalidItemRejectsTheWholeBatchBeforeAnyWrite() {
        UserSvcImpl svc = service();
        svc.replacePermissionAttributes("u1", Map.of("region", List.of("east")), "A");
        List<List<PermissionAttributeImport>> invalid = List.of(
                List.of(),
                List.of(item("u1", "region", List.of("north")), item("onlyB", "region", List.of("b"))),
                List.of(item("u1", "region", List.of("north")), item("ghost", "region", List.of("g"))),
                List.of(item("u1", "region", List.of("north")), item("u1", "code", List.of("E1"))),
                List.of(item("u1", "region", List.of("north")), item("u2")),
                List.of(item("u1", "region", List.of("north")), item("", "code", List.of("E1"))),
                List.of(item("u1", "region", List.of("north"), "ID", List.of("x"))),
                List.of(item("u1", "region", List.of("north"), " ", List.of("x"))),
                List.of(item("u1", "region", List.of("north"), "code", null)));
        for (List<PermissionAttributeImport> batch : invalid) {
            assertThrows(RuntimeException.class, () -> svc.importPermissionAttributes(batch, "A"), batch.toString());
        }
        // A domain B caller cannot reach a domain A member either.
        assertThrows(RuntimeException.class,
                () -> svc.importPermissionAttributes(List.of(item("u1", "region", List.of("b"))), "B"));

        assertEquals(Map.of("region", List.of("east")), attributes("u1", "A"));
        assertEquals(Map.of(), attributes("u2", "A"));
    }

    @Test
    void aWriteFailureLeavesNoPartOfTheBatch() {
        service().replacePermissionAttributes("u1", Map.of("region", List.of("east")), "A");
        SysUserPermissionAttrDao real = new SysUserPermissionAttrDaoJdbcImpl(jdbc);
        AtomicInteger inserts = new AtomicInteger();
        // The first member is written, then inserting the second fails.
        SysUserPermissionAttrDao failingSecondInsert = (SysUserPermissionAttrDao) Proxy.newProxyInstance(
                SysUserPermissionAttrDao.class.getClassLoader(), new Class<?>[] { SysUserPermissionAttrDao.class },
                (proxy, method, args) -> {
                    if (method.getName().equals("insertBatch") && inserts.incrementAndGet() == 2) {
                        throw new IllegalStateException("injected failure");
                    }
                    try {
                        return method.invoke(real, args);
                    } catch (InvocationTargetException error) {
                        throw error.getCause();
                    }
                });

        assertThrows(IllegalStateException.class, () -> service(failingSecondInsert).importPermissionAttributes(List.of(
                item("u1", "region", List.of("north")), item("u2", "region", List.of("south"))), "A"));

        assertEquals(Map.of("region", List.of("east")), attributes("u1", "A"));
        assertEquals(Map.of(), attributes("u2", "A"));
    }

    @Test
    void importedAndManuallyEditedAttributesAreTheSameState() {
        UserSvcImpl svc = service();
        svc.importPermissionAttributes(List.of(item("u1", "region", List.of("north"), "code", List.of("E1"))), "A");
        // The member editor reads the attributes and saves the whole set back with one change.
        Map<String, List<String>> edited = new HashMap<>(attributes("u1", "A"));
        edited.put("region", List.of("west"));
        svc.replacePermissionAttributes("u1", edited, "A");
        svc.importPermissionAttributes(List.of(item("u1", "level", List.of("L2"))), "A");

        assertEquals(Map.of("region", List.of("west"), "code", List.of("E1"), "level", List.of("L2")),
                attributes("u1", "A"));
        assertEquals(List.of("code", "level", "region"), svc.getPermissionAttributeCatalog("A").custom().stream()
                .map(PermissionAttributeCatalog.Parameter::name).sorted().toList());
        assertEquals(new PermissionAttributeCatalog.Parameter("region", "{{principal.region}}", "array"),
                svc.getPermissionAttributeCatalog("A").custom().stream()
                        .filter(parameter -> parameter.name().equals("region")).findFirst().orElseThrow());
        assertTrue(svc.getPermissionAttributeCatalog("A").account().contains(
                new PermissionAttributeCatalog.Parameter("userName", "{{account.userName}}", "string")));
    }

    @Test
    void theHttpEntryTakesAJsonArrayInTheCallersDomain() throws Exception {
        GenericApplicationContext context = new GenericApplicationContext();
        User admin = (User) Proxy.newProxyInstance(User.class.getClassLoader(), new Class<?>[] { User.class },
                (proxy, method, args) -> switch (method.getName()) {
                    case "getId" -> "admin";
                    case "getDomainId" -> "A";
                    default -> null;
                });
        var identity = org.mockito.Mockito.mock(SaTokenIdentityService.class);
        org.mockito.Mockito.when(identity.getCurrentUser()).thenReturn(admin);
        context.getBeanFactory().registerSingleton("identity", identity);
        context.refresh();
        new SpringBeanUtil().setApplicationContext(context);
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new UserController(service(), null, null, null)).build();

        mvc.perform(post("/user/importPermissionAttributes").contentType(MediaType.APPLICATION_JSON).content("""
                [{"userId":"u1","attributes":{"region":["north","south"]}},
                 {"userId":"u2","attributes":{"code":["E2"]}}]"""))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data").value(2));

        assertEquals(Map.of("region", Arrays.asList("north", "south")), attributes("u1", "A"));
        assertEquals(Map.of("code", List.of("E2")), attributes("u2", "A"));
    }
}
