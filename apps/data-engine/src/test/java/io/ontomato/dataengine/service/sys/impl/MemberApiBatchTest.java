package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.lang.reflect.Proxy;
import java.lang.reflect.InvocationTargetException;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;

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
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysDomainMembershipDaoJdbcImpl;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.dao.sys.impl.SysUserDaoJdbcImpl;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.bean.ApiKeyBatchResult;
import io.ontomato.dataengine.service.sys.bean.UserBatchItem;
import io.ontomato.dataengine.service.sys.bean.UserBatchResult;
import io.ontomato.dataengine.test.InMemoryDao;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SpringBeanUtil;

/**
 * User batch import and batch API Key issuance over production user and membership tables
 * in an isolated H2 database with a real transaction manager.
 */
class MemberApiBatchTest {

    JdbcTemplate jdbc;
    TransactionTemplate transactions;
    SysUserDao userDao;
    SysDomainMembershipDao membershipDao;
    SysApiKeyDao apiKeyDao;
    DomainMembershipSvc memberships;

    @BeforeEach
    void database() {
        io.ontomato.dataengine.core.utils.AuthCryptoTestSupport.installEphemeral();
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:member-" + UUID.randomUUID() + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1;LOCK_TIMEOUT=10000");
        jdbc = new JdbcTemplate(dataSource);
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        jdbc.execute(io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao.get(SysUser.class).ddl());
        jdbc.execute(io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao.get(SysDomainMembership.class).ddl());
        jdbc.execute(io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao.get(SysApiKey.class).ddl());
        userDao = new SysUserDaoJdbcImpl(jdbc);
        membershipDao = new SysDomainMembershipDaoJdbcImpl(jdbc);
        apiKeyDao = new SysApiKeyDaoJdbcImpl(jdbc);
        memberships = new DomainMembershipSvc(membershipDao,
                new InMemoryDao<>(List.of(new SysDomain("A", "A", ""), new SysDomain("B", "B", ""))).proxy(SysDomainDao.class),
                userDao);
        insertAccount("alice", "Alice");
        insertAccount("admin-a", "Admin A");
        insertAccount("only-b", "Only B");
        insertAccount("superAdmin", "Platform");
        memberships.add("alice", "A", false);
        memberships.add("alice", "B", false);
        memberships.add("admin-a", "A", true);
        memberships.add("only-b", "B", false);
    }

    void insertAccount(String id, String name) {
        SysUser user = DomainIdentityContractTest.account(id);
        user.setUserName(name);
        user.setEmail(id + "@corp.example");
        // InMemory helper sets the id; the JDBC insert keeps the given id.
        userDao.insert(user);
    }

    UserSvcImpl service() {
        return new UserSvcImpl(userDao, null, null, null, memberships, membershipDao, apiKeyDao, transactions, jdbc,
                org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(), org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), io.ontomato.dataengine.test.NoDerivedAttributes.sources());
    }

    SysUser stored(String id) {
        return userDao.getById(id);
    }

    @Test
    void createsWithoutPasswordAndUpdatesOnlyProvidedFields() {
        UserSvcImpl svc = service();
        String alicePassword = stored("alice").getLoginPasswd();

        List<UserBatchResult> results = svc.importUserBatch(List.of(
                new UserBatchItem("new-user", "New User", null, "new@corp.example", null, null),
                new UserBatchItem("alice", null, null, null, null, "updated notes")), "A");

        assertEquals(2, results.size());
        assertEquals(new UserBatchResult("new-user", results.get(0).userId(), true, true), results.get(0));
        assertEquals(new UserBatchResult("alice", "alice", false, false), results.get(1));

        // New accounts carry no local password and join as ordinary members.
        SysUser created = userDao.queryList(CSysUser.builder().loginCodeEqual("new-user").build()).getFirst();
        assertEquals("", created.getLoginPasswd());
        assertEquals(Integer.valueOf(1), created.getActive());
        assertEquals(Integer.valueOf(1), created.getEnable());
        assertNotNull(memberships.get(created.getId(), "A"));
        assertEquals(Integer.valueOf(0), memberships.get(created.getId(), "A").getIsAdmin());

        // Partial update keeps unprovided fields and never touches passwords or admin flags.
        assertEquals("Alice", stored("alice").getUserName());
        assertEquals("alice@corp.example", stored("alice").getEmail());
        assertEquals("updated notes", stored("alice").getNotes());
        assertEquals(alicePassword, stored("alice").getLoginPasswd());
        assertEquals(Integer.valueOf(0), memberships.get("alice", "A").getIsAdmin());

        // Explicit empty clears an optional profile field.
        svc.importUserBatch(List.of(new UserBatchItem("alice", null, null, "", null, null)), "A");
        assertEquals("", stored("alice").getEmail());

        // userName defaults to loginCode when absent on creation.
        List<UserBatchResult> defaulted = svc.importUserBatch(
                List.of(new UserBatchItem("plain-user", null, null, null, null, null)), "A");
        assertEquals("plain-user", stored(defaulted.getFirst().userId()).getUserName());
    }

    @Test
    void repeatCallsDoNotDuplicateOrReplay() {
        UserSvcImpl svc = service();
        List<UserBatchItem> batch = List.of(
                new UserBatchItem("repeat-user", "Repeat", null, null, null, null),
                new UserBatchItem("alice", "Alice Renamed", null, null, null, null));
        List<UserBatchResult> first = svc.importUserBatch(batch, "A");
        assertTrue(first.get(0).created());
        assertTrue(first.get(0).joined());

        List<UserBatchResult> second = svc.importUserBatch(batch, "A");
        assertFalse(second.get(0).created());
        assertFalse(second.get(0).joined());
        assertFalse(second.get(1).created());
        assertFalse(second.get(1).joined());

        assertEquals(1, userDao.queryList(CSysUser.builder().loginCodeEqual("repeat-user").build()).size());
        assertEquals("Alice Renamed", stored("alice").getUserName());
    }

    @Test
    void reviewPartialProfileWriteCannotRestoreConcurrentCredentialsOrEnabledState() throws Exception {
        SysUserDao real = userDao;
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        AtomicBoolean firstWrite = new AtomicBoolean(true);
        userDao = (SysUserDao) Proxy.newProxyInstance(SysUserDao.class.getClassLoader(),
                new Class<?>[] { SysUserDao.class }, (proxy, method, args) -> {
                    if ((method.getName().equals("update") || method.getName().equals("updateSelective"))
                            && firstWrite.compareAndSet(true, false)) {
                        paused.countDown();
                        assertTrue(resume.await(10, TimeUnit.SECONDS));
                    }
                    try {
                        return method.invoke(real, args);
                    } catch (InvocationTargetException error) {
                        throw error.getCause();
                    }
                });
        UserSvcImpl svc = service();
        String changedPassword = UserEncryptUtil.dbPasswdEnc("changed-test-password");
        try (var threads = Executors.newFixedThreadPool(2)) {
            try {
                Future<?> profile = threads.submit(() -> svc.importUserBatch(List.of(
                        new UserBatchItem("alice", null, null, null, null, "new notes")), "A"));
                assertTrue(paused.await(10, TimeUnit.SECONDS));
                Future<?> identityChange = threads.submit(() -> jdbc.update(
                        "UPDATE sys_user SET login_passwd = ?, enable = 0 WHERE id = 'alice'", changedPassword));
                try {
                    identityChange.get(500, TimeUnit.MILLISECONDS);
                } catch (TimeoutException serializedByAccountLock) {
                    // A correctly locked profile write may finish first; the explicit identity change then follows.
                }
                resume.countDown();
                profile.get(10, TimeUnit.SECONDS);
                identityChange.get(10, TimeUnit.SECONDS);
                assertAll(
                        () -> assertEquals(changedPassword, stored("alice").getLoginPasswd()),
                        () -> assertEquals(0, stored("alice").getEnable()),
                        () -> assertEquals("new notes", stored("alice").getNotes()));
            } finally {
                resume.countDown();
            }
        }
    }

    @Test
    void reviewMissingEnabledFieldMustNotDisableAnAccount() throws Exception {
        withCurrentUser("superAdmin", null, () -> {});
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new UserController(service(), null, null, null)).build();
        boolean rejected;
        try {
            rejected = mvc.perform(post("/user/setGlobalUserEnabled").contentType(MediaType.APPLICATION_JSON)
                    .content("{\"userId\":\"alice\"}"))
                    .andReturn().getResponse().getStatus() >= 400;
        } catch (Exception rejectedByValidation) {
            rejected = true;
        }
        boolean requestRejected = rejected;
        assertAll(() -> assertTrue(requestRejected), () -> assertEquals(1, stored("alice").getEnable()));
    }

    @Test
    void reviewEmptyLoginCodeMustNotSearchAllAccountsByPassword() {
        SysUser password = new SysUser();
        password.setLoginPasswd(UserEncryptUtil.dbPasswdEnc("known-test-password"));
        userDao.updateSelective("alice", password);
        io.ontomato.dataengine.service.sys.bean.SSOSvcImpl local = new io.ontomato.dataengine.service.sys.bean.SSOSvcImpl(
                service(), null, new io.ontomato.dataengine.config.SSOProps());
        assertNull(local.loadLocalUserByCredentials("", "known-test-password"));
        assertNull(local.loadLocalUserByCredentials(null, "known-test-password"));
    }

    @Test
    void duplicateAndInvalidInputsRejectTheWholeBatch() {
        UserSvcImpl svc = service();
        int usersBefore = userDao.queryList(CSysUser.builder().build()).size();
        int membersBefore = membershipDao.queryList(CSysDomainMembership.builder().domainIdEqual("A").build()).size();

        List<List<UserBatchItem>> invalid = List.of(
                List.of(),
                List.of(new UserBatchItem("dup", "D1", null, null, null, null),
                        new UserBatchItem("dup", "D2", null, null, null, null)),
                List.of(new UserBatchItem("  ", "Blank", null, null, null, null)),
                List.of(new UserBatchItem("alice", "  ", null, null, null, null)),
                List.of(new UserBatchItem("ok-user", "Ok", null, null, null, null),
                        new UserBatchItem("superAdmin", "Platform", null, null, null, null)),
                List.of(new UserBatchItem("ghost-disabled", "Ghost", null, null, null, null)));
        // Prepare a disabled account for the last case.
        SysUser disabled = DomainIdentityContractTest.account("ghost-disabled");
        disabled.setEnable(0);
        userDao.insert(disabled);

        for (List<UserBatchItem> batch : invalid) {
            assertThrows(RuntimeException.class, () -> svc.importUserBatch(batch, "A"), batch.toString());
        }
        assertThrows(RuntimeException.class,
                () -> svc.importUserBatch(List.of(new UserBatchItem("alice", "X", null, null, null, null)), "ghost-domain"));

        assertEquals(usersBefore + 1, userDao.queryList(CSysUser.builder().build()).size());
        assertEquals(membersBefore, membershipDao.queryList(CSysDomainMembership.builder().domainIdEqual("A").build()).size());
        assertNull(memberships.get(userDao.queryList(CSysUser.builder().loginCodeEqual("ok-user").build())
                .stream().findFirst().map(SysUser::getId).orElse("missing"), "A"));
    }

    @Test
    void builtInAdminCannotJoinAnotherDomainThroughBatch() {
        UserSvcImpl svc = service();
        assertThrows(RuntimeException.class, () -> svc.importUserBatch(
                List.of(new UserBatchItem("admin-a", null, null, null, null, "cross-domain")), "B"));
        assertNull(memberships.get("admin-a", "B"));
        assertEquals("Admin A", stored("admin-a").getUserName());
    }

    @Test
    void preProvisionedAccountsRejectEmptyPasswords() {
        UserSvcImpl svc = service();
        svc.importUserBatch(List.of(new UserBatchItem("nopass-user", "No Pass", null, null, null, null)), "A");

        io.ontomato.dataengine.service.sys.bean.SSOSvcImpl local = new io.ontomato.dataengine.service.sys.bean.SSOSvcImpl(
                svc, null, new io.ontomato.dataengine.config.SSOProps());
        assertNull(local.loadLocalUserByCredentials("nopass-user", ""));
        assertNull(local.loadLocalUserByCredentials("nopass-user", null));
        assertNull(svc.getUserByLoginCodeAndPassword("nopass-user", UserEncryptUtil.dbPasswdEnc("")));
        // The DAO stores the external no-password marker as ""; the auth entry above hashes first,
        // so a raw empty never reaches this query over the real login path.
        assertNotNull(svc.getUserByLoginCodeAndPassword("nopass-user", ""));
    }

    @Test
    void apiKeyBatchSkipsHoldersByDefaultAndReplacesTheirKeysExplicitly() {
        UserSvcImpl svc = service();
        List<ApiKeyBatchResult> issued = svc.issueApiKeyBatch(List.of("alice", "admin-a"), false, "A");
        assertEquals(2, issued.size());
        assertTrue(issued.get(0).issued());
        assertNotNull(issued.get(0).apiKey());
        assertEquals("alice", issued.get(0).loginCode());

        // The plaintext is stored only as a hash, under the given name.
        SysApiKey stored = keysOf("alice").getFirst();
        assertNotEquals(issued.get(0).apiKey(), stored.getKeyHash());
        assertEquals(stored.getKeyHash(), ApiKeyUtil.hashApiKey(issued.get(0).apiKey()));
        assertFalse(stored.getName().isBlank());
        assertNotNull(svc.getUserByApiKeyHash(stored.getKeyHash()));

        // A member who created a Key personally is a holder too.
        String own = svc.createApiKey("alice", "A", "laptop").apiKey();
        List<ApiKeyBatchResult> skipped = svc.issueApiKeyBatch(List.of("alice", "admin-a"), false, "A");
        assertFalse(skipped.get(0).issued());
        assertNull(skipped.get(0).apiKey());
        assertEquals(2, keysOf("alice").size());

        List<ApiKeyBatchResult> reissued = svc.issueApiKeyBatch(List.of("alice"), true, "A");
        assertTrue(reissued.get(0).issued());
        assertNull(svc.getUserByApiKeyHash(stored.getKeyHash()));
        assertNull(svc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(own)));
        assertEquals(1, keysOf("alice").size());
        assertNotNull(svc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(reissued.get(0).apiKey())));

        // Revocation removes every Key; the next default batch issues again.
        svc.revokeApiKeys("alice", "A");
        assertTrue(keysOf("alice").isEmpty());
        List<ApiKeyBatchResult> afterRevoke = svc.issueApiKeyBatch(List.of("alice"), false, "A");
        assertTrue(afterRevoke.get(0).issued());
    }

    @Test
    void membersManageOnlyTheirOwnKeys() {
        UserSvcImpl svc = service();
        var laptop = svc.createApiKey("alice", "A", "  laptop  ");
        var ci = svc.createApiKey("alice", "A", "ci");
        assertEquals("laptop", laptop.name());
        assertNotEquals(laptop.apiKey(), ci.apiKey());
        assertEquals(List.of("laptop", "ci"), svc.listApiKeys("alice", "A").stream().map(UserSvc.ApiKeyView::name).sorted(
                java.util.Comparator.reverseOrder()).toList());
        assertTrue(svc.listApiKeys("alice", "B").isEmpty());

        // A use is recorded on the Key, and only on that Key.
        assertEquals("alice", svc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(ci.apiKey())).getId());
        assertNotNull(apiKeyDao.getById(ci.id()).getLastUsedTime());
        assertNull(apiKeyDao.getById(laptop.id()).getLastUsedTime());

        // Another member's Key, or one of the same member in another domain, counts as missing.
        assertThrows(RuntimeException.class, () -> svc.deleteApiKey("admin-a", "A", ci.id()));
        assertThrows(RuntimeException.class, () -> svc.deleteApiKey("alice", "B", ci.id()));
        svc.deleteApiKey("alice", "A", ci.id());
        assertNull(svc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(ci.apiKey())));
        assertNotNull(svc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(laptop.apiKey())));

        assertThrows(RuntimeException.class, () -> svc.createApiKey("alice", "A", ""));
        assertThrows(RuntimeException.class, () -> svc.createApiKey("alice", "A", "x".repeat(65)));
        assertThrows(RuntimeException.class, () -> svc.createApiKey("only-b", "A", "laptop"));
    }

    List<SysApiKey> keysOf(String userId) {
        return apiKeyDao.queryList(CSysApiKey.builder().userIdEqual(userId).domainIdEqual("A").build());
    }

    @Test
    void apiKeyBatchWithAnInvalidMemberWritesNothing() {
        UserSvcImpl svc = service();
        assertThrows(RuntimeException.class,
                () -> svc.issueApiKeyBatch(List.of("alice", "only-b"), false, "A"));
        assertThrows(RuntimeException.class,
                () -> svc.issueApiKeyBatch(List.of("alice", "alice"), false, "A"));
        assertThrows(RuntimeException.class,
                () -> svc.issueApiKeyBatch(List.of("alice", "ghost"), false, "A"));
        assertTrue(keysOf("alice").isEmpty());
    }

    @Test
    void concurrentDefaultIssuesDoNotBothIssue() throws Exception {
        // Positive first: real row locks serialize the two racers; exactly one issues.
        SysApiKeyDao realKeys = apiKeyDao;
        CountDownLatch paused = new CountDownLatch(1);
        CountDownLatch resume = new CountDownLatch(1);
        AtomicBoolean firstWrite = new AtomicBoolean(true);
        apiKeyDao = (SysApiKeyDao) Proxy.newProxyInstance(SysApiKeyDao.class.getClassLoader(),
                new Class<?>[] { SysApiKeyDao.class }, (proxy, method, args) -> {
                    if (method.getName().equals("insert") && firstWrite.compareAndSet(true, false)) {
                        paused.countDown();
                        assertTrue(resume.await(10, TimeUnit.SECONDS));
                    }
                    try {
                        return method.invoke(realKeys, args);
                    } catch (InvocationTargetException error) {
                        throw error.getCause();
                    }
                });
        UserSvcImpl svc = service();
        List<ApiKeyBatchResult> first;
        List<ApiKeyBatchResult> second;
        try (var pool = Executors.newFixedThreadPool(2)) {
            Future<List<ApiKeyBatchResult>> firstCall = pool.submit(
                    () -> svc.issueApiKeyBatch(List.of("alice"), false, "A"));
            assertTrue(paused.await(10, TimeUnit.SECONDS));
            Future<List<ApiKeyBatchResult>> secondCall = pool.submit(
                    () -> svc.issueApiKeyBatch(List.of("alice"), false, "A"));
            Thread.sleep(500);
            resume.countDown();
            first = firstCall.get(10, TimeUnit.SECONDS);
            second = secondCall.get(10, TimeUnit.SECONDS);
        } finally {
            resume.countDown();
        }
        assertTrue(first.getFirst().issued());
        assertNotNull(first.getFirst().apiKey());
        assertFalse(second.getFirst().issued());
        assertNull(second.getFirst().apiKey());
        apiKeyDao = realKeys;
        assertEquals(1, keysOf("alice").size());

        // Negative control: without row locks both racers see no Key and both issue one.
        svc.revokeApiKeys("alice", "A");
        java.util.concurrent.CyclicBarrier bothAtWrite = new java.util.concurrent.CyclicBarrier(2);
        SysApiKeyDao racyKeys = (SysApiKeyDao) Proxy.newProxyInstance(
                SysApiKeyDao.class.getClassLoader(), new Class<?>[] { SysApiKeyDao.class },
                (proxy, method, args) -> {
                    if (method.getName().equals("insert")) {
                        bothAtWrite.await(10, TimeUnit.SECONDS);
                    }
                    try {
                        return method.invoke(realKeys, args);
                    } catch (InvocationTargetException error) {
                        throw error.getCause();
                    }
                });
        UserSvcImpl racy = new UserSvcImpl(userDao, null, null, null, memberships, membershipDao, racyKeys,
                transactions, io.ontomato.dataengine.test.EmptyLockTables.jdbcTemplate(), org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(), org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), io.ontomato.dataengine.test.NoDerivedAttributes.sources());
        List<ApiKeyBatchResult> racyFirst;
        List<ApiKeyBatchResult> racySecond;
        try (var pool = Executors.newFixedThreadPool(2)) {
            Future<List<ApiKeyBatchResult>> racyCall = pool.submit(
                    () -> racy.issueApiKeyBatch(List.of("alice"), false, "A"));
            Future<List<ApiKeyBatchResult>> racyCall2 = pool.submit(
                    () -> racy.issueApiKeyBatch(List.of("alice"), false, "A"));
            racyFirst = racyCall.get(10, TimeUnit.SECONDS);
            racySecond = racyCall2.get(10, TimeUnit.SECONDS);
        }
        assertTrue(racyFirst.getFirst().issued() && racySecond.getFirst().issued());
        assertEquals(2, keysOf("alice").size(), "without the row lock both racers issue a Key");
    }

    @Test
    void globalEnableDisableFollowsExistingIdentityChecks() {
        UserSvcImpl svc = service();
        withCurrentUser("superAdmin", null, () -> {
            svc.setGlobalUserEnabled("alice", false);
            assertNull(memberships.identity("alice", "A"));
            var disabled = svc.searchGlobalAccounts("alice", 1, 20).getData().getFirst();
            assertFalse(disabled.enabled());
            assertEquals(2, disabled.domains().size());
            svc.setGlobalUserEnabled("alice", true);
            assertNotNull(memberships.identity("alice", "A"));
            assertTrue(svc.searchGlobalAccounts("alice", 1, 20).getData().getFirst().enabled());
            assertThrows(RuntimeException.class, () -> svc.setGlobalUserEnabled("admin-a", false));
            assertThrows(RuntimeException.class, () -> svc.setGlobalUserEnabled("superAdmin", false));
            assertThrows(RuntimeException.class, () -> svc.setGlobalUserEnabled("ghost", true));
        });
        withCurrentUser("alice", "A", () -> {
            assertThrows(RuntimeException.class, () -> svc.setGlobalUserEnabled("only-b", false));
            assertThrows(RuntimeException.class, () -> svc.searchGlobalAccounts("", 1, 20));
        });
    }

    @Test
    void setGlobalUserEnabledRequiresAnExplicitBoolean() throws Exception {
        withCurrentUser("superAdmin", null, () -> {});
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new UserController(service(), null, null, null)).build();
        for (String body : List.of("{\"userId\":\"alice\"}",
                "{\"userId\":\"alice\",\"enabled\":null}",
                "{\"userId\":\"alice\",\"enabled\":\"yes\"}",
                "{\"userId\":\"alice\",\"enabled\":1}",
                "{\"userId\":\"alice\",\"enabled\":[]}")) {
            int status;
            try {
                status = mvc.perform(post("/user/setGlobalUserEnabled").contentType(MediaType.APPLICATION_JSON)
                        .content(body)).andReturn().getResponse().getStatus();
            } catch (Exception rejected) {
                status = 400;
            }
            assertTrue(status >= 400, body);
        }
        assertEquals(1, stored("alice").getEnable());
        mvc.perform(post("/user/setGlobalUserEnabled").contentType(MediaType.APPLICATION_JSON)
                .content("{\"userId\":\"alice\",\"enabled\":false}")).andExpect(status().isOk());
        assertEquals(0, stored("alice").getEnable());
        mvc.perform(post("/user/setGlobalUserEnabled").contentType(MediaType.APPLICATION_JSON)
                .content("{\"userId\":\"alice\",\"enabled\":true}")).andExpect(status().isOk());
        assertEquals(1, stored("alice").getEnable());
    }

    @Test
    void disabledAccountsLoseTokenAndKeyAdmissionUntilReenabled() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        String token = f.login("alice", "A");
        assertNotNull(SaTokenSession.getUserByToken(token));
        String key = f.userSvc.createApiKey("alice", "A", "laptop").apiKey();
        assertNotNull(f.keyIdentity(key));
        f.login("superAdmin", null);
        f.userSvc.setGlobalUserEnabled("alice", false);
        assertNull(SaTokenSession.getUserByToken(token));
        assertNull(f.keyIdentity(key));
        f.userSvc.setGlobalUserEnabled("alice", true);
        // The token session itself was never destroyed and the Key hash was untouched by the
        // disable, so the same token and the same Key admit again after re-enabling.
        assertNotNull(SaTokenSession.getUserByToken(token));
        assertNotNull(f.keyIdentity(key));
    }

    @Test
    void existingDomainIdentityGateStillPasses() throws Exception {
        DomainIdentityContractTest.main(new String[0]);
    }

    void withCurrentUser(String id, String domainId, Runnable action) {
        GenericApplicationContext context = new GenericApplicationContext();
        User current = (User) Proxy.newProxyInstance(User.class.getClassLoader(), new Class<?>[] { User.class },
                (proxy, method, args) -> switch (method.getName()) {
                    case "getId" -> id;
                    case "getDomainId" -> domainId;
                    default -> null;
                });
        var identity = org.mockito.Mockito.mock(SaTokenIdentityService.class);
        org.mockito.Mockito.when(identity.getCurrentUser()).thenReturn(current);
        context.getBeanFactory().registerSingleton("identity", identity);
        context.refresh();
        new SpringBeanUtil().setApplicationContext(context);
        action.run();
    }

    @Test
    void theHttpEntriesTakeJsonInTheCallersDomain() throws Exception {
        withCurrentUser("admin", "A", () -> {});
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new UserController(service(), null, null, null)).build();

        mvc.perform(post("/user/importUserBatch").contentType(MediaType.APPLICATION_JSON).content("""
                [{"loginCode":"http-user","userName":"Http User","email":"http@corp.example"},
                 {"loginCode":"alice","notes":"http notes"}]"""))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data[0].loginCode").value("http-user"))
                .andExpect(jsonPath("$.data[0].created").value(true))
                .andExpect(jsonPath("$.data[0].joined").value(true))
                .andExpect(jsonPath("$.data[1].created").value(false));

        // The batch contract carries no password field: an unknown credential key must not create a password.
        mvc.perform(post("/user/importUserBatch").contentType(MediaType.APPLICATION_JSON).content("""
                [{"loginCode":"evil","userName":"Evil","loginPasswd":"secret"}]"""))
                .andExpect(status().isOk());
        SysUser evil = userDao.queryList(CSysUser.builder().loginCodeEqual("evil").build())
                .stream().findFirst().orElse(null);
        if (evil != null) {
            assertEquals("", evil.getLoginPasswd());
            membershipDao.deleteByCdt(CSysDomainMembership.builder().userIdEqual(evil.getId()).build());
            userDao.deleteById(evil.getId());
        }

        // Issuing Keys needs the administrator's own interactive login.
        try (var session = org.mockito.Mockito.mockStatic(io.ontomato.dataengine.util.SaTokenSession.class)) {
            session.when(io.ontomato.dataengine.util.SaTokenSession::isInteractiveLogin).thenReturn(true);
            mvc.perform(post("/user/issueApiKeyBatch").contentType(MediaType.APPLICATION_JSON).content("""
                    {"userIds":["alice"],"regenerate":false}"""))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data[0].issued").value(true))
                    .andExpect(jsonPath("$.data[0].apiKey").exists());
        }

        assertNotNull(memberships.get(
                userDao.queryList(CSysUser.builder().loginCodeEqual("http-user").build()).getFirst().getId(), "A"));
        assertEquals("http notes", stored("alice").getNotes());
    }
}
