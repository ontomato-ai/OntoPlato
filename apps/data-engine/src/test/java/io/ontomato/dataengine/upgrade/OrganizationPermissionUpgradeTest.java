package io.ontomato.dataengine.upgrade;

import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import io.ontomato.dataengine.test.PostgresTestDatabase;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.*;
import io.ontomato.dataengine.service.sys.OrganizationSvc.SharedScopeCoverage;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.OrganizationSvcImpl;
import io.ontomato.dataengine.service.sys.impl.OrganizationWorld;
import io.ontomato.dataengine.service.sys.impl.ParameterizedRowConditionExecutionTest;
import io.ontomato.dataengine.service.sys.impl.ParameterizedRowPermissionSvc;

/**
 * The one-time upgrade of a 4.0.0/4.0.1 database in PostgreSQL, the system database, whose DDL is transactional: the
 * shares, the row condition rewrite, the backups and the membership columns commit or roll back together.
 *
 * <p>The 4.0 database: Sales > East, Ops beside. head and deputy are Sales positions of rMgr, whose data policy had the
 * aggregation switch on; clerk did not. u1 holds head and belongs to Sales and Ops (primary Sales), u2 belongs to
 * East, u3 to Sales.
 */
class OrganizationPermissionUpgradeTest {

    private final PostgresTestDatabase database = new PostgresTestDatabase();

    JdbcTemplate jdbc;
    TransactionTemplate transactions;
    DriverManagerDataSource dataSource;

    @AfterEach
    void cleanup() {
        database.close();
    }

    @BeforeEach
    void schema() {
        jdbc = database.open();
        dataSource = database.dataSource();
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
    }

    /**
     * The tables the new version finds at startup on a 4.0 database: those of 4.0, which had primary_org and the
     * switch table, and the ones the JDBC initializer creates because they are missing.
     */
    void fourPointZero() {
        jdbc.execute("CREATE TABLE sys_org_membership (id VARCHAR(1024) PRIMARY KEY, domain_id VARCHAR(255), "
                + "user_id VARCHAR(255), org_id VARCHAR(255), primary_org INTEGER, create_time TIMESTAMP, modify_time TIMESTAMP)");
        jdbc.execute("CREATE TABLE sys_post_managed_org_rows (id VARCHAR(1024) PRIMARY KEY, domain_id VARCHAR(255), "
                + "post_id VARCHAR(255), create_time TIMESTAMP, modify_time TIMESTAMP)");
        for (Class<? extends Entity> table : List.of(SysOrgUnit.class, SysOrgPosition.class, SysOrgPositionAssignment.class,
                SysOrgRoleGrant.class, SysOrgGrantScope.class, SysRole.class, SysPost.class, SysRolePostRlt.class,
                SysUser.class, SysDomain.class, SysDomainMembership.class, SysDataPermission.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(table).ddl());
        }
        new SysDomainDaoJdbcImpl(jdbc).insert(new SysDomain("A", "A", ""));
        for (String userId : List.of("u1", "u2", "u3")) {
            SysUser user = new SysUser();
            user.setId(userId);
            user.setLoginCode(userId);
            user.setUserName(userId);
            user.setActive(1);
            user.setEnable(1);
            new SysUserDaoJdbcImpl(jdbc).insert(user);
            new SysDomainMembershipDaoJdbcImpl(jdbc).insert(SysDomainMembership.builder()
                    .domainId("A").userId(userId).isAdmin(0).build());
        }
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('sales', 'A', '0', 'Sales', 0)");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('east', 'A', 'sales', 'East', 0)");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('ops', 'A', '0', 'Ops', 1)");
        for (String role : List.of("rMgr", "rStaff", "rOp")) {
            jdbc.update("INSERT INTO sys_role (id, domain_id, role_name) VALUES (?, 'A', ?)", role, role);
        }
        for (String position : List.of("head", "deputy", "clerk")) {
            jdbc.update("INSERT INTO sys_org_position (id, domain_id, org_id, name) VALUES (?, 'A', 'sales', ?)", position, position);
        }
        role("g-head", "position", "head", "rMgr");
        role("g-deputy", "position", "deputy", "rMgr");
        role("g-clerk", "position", "clerk", "rOp");
        role("g-sales", "subtree", "sales", "rStaff");
        role("g-ops", "subtree", "ops", "rOp");
        member("m1", "u1", "sales", 1);
        member("m2", "u1", "ops", 0);
        member("m3", "u2", "east", 1);
        member("m4", "u3", "sales", 1);
        jdbc.update("INSERT INTO sys_org_position_assignment (id, domain_id, position_id, user_id) VALUES ('a1', 'A', 'head', 'u1')");
        // The switch is on for mgrPolicy (a data policy of rMgr) and, wrongly, for opPolicy (an operation policy).
        jdbc.update("INSERT INTO sys_post_managed_org_rows (id, domain_id, post_id) VALUES ('s1', 'A', 'mgrPolicy')");
        jdbc.update("INSERT INTO sys_post_managed_org_rows (id, domain_id, post_id) VALUES ('s2', 'A', 'opPolicy')");
        jdbc.update("INSERT INTO sys_post (id, domain_id, post_type) VALUES ('mgrPolicy', 'A', 2)");
        jdbc.update("INSERT INTO sys_post (id, domain_id, post_type) VALUES ('opPolicy', 'A', 1)");
        jdbc.update("INSERT INTO sys_role_post_rlt (id, role_id, post_id, post_type) VALUES ('rp1', 'rMgr', 'mgrPolicy', 2)");
        jdbc.update("INSERT INTO sys_role_post_rlt (id, role_id, post_id, post_type) VALUES ('rp2', 'rOp', 'opPolicy', 1)");
    }

    void role(String id, String type, String sourceId, String roleId) {
        jdbc.update("INSERT INTO sys_org_role_grant (id, domain_id, grant_type, source_id, role_id) VALUES (?, 'A', ?, ?, ?)",
                id, type, sourceId, roleId);
    }

    void member(String id, String userId, String orgId, int primary) {
        jdbc.update("INSERT INTO sys_org_membership (id, domain_id, user_id, org_id, primary_org) VALUES (?, 'A', ?, ?, ?)",
                id, userId, orgId, primary);
    }

    void rule(String id, int dataType, String permission) {
        jdbc.update("INSERT INTO sys_data_permission (id, post_id, data_type, class_name, permission) "
                + "VALUES (?, 'p', ?, 'lead', ?)", id, dataType, permission);
    }

    String permission(String id) {
        return jdbc.queryForObject("SELECT permission FROM sys_data_permission WHERE id = ?", String.class, id);
    }

    OrganizationPermissionUpgrade upgrade() {
        return upgrade(jdbc);
    }

    OrganizationPermissionUpgrade upgrade(JdbcTemplate template) {
        return new OrganizationPermissionUpgrade(template, new SysOrgGrantScopeDaoJdbcImpl(jdbc), transactions);
    }

    int count(String sql) {
        return jdbc.queryForObject(sql, Integer.class);
    }

    boolean tableExists(String table) {
        return count("SELECT COUNT(*) FROM information_schema.tables WHERE table_name = '" + table
                + "' AND table_schema = CURRENT_SCHEMA") > 0;
    }

    Set<String> membershipColumns() {
        return Set.copyOf(jdbc.queryForList("SELECT column_name FROM information_schema.columns "
                + "WHERE table_name = 'sys_org_membership' AND table_schema = CURRENT_SCHEMA", String.class));
    }

    Set<String> scopes() {
        return Set.copyOf(jdbc.queryForList("SELECT grant_type || ':' || source_id || ' -> ' || scope_type "
                + "|| COALESCE(':' || target_id, '') || COALESCE(':' || user_id, '') FROM sys_org_grant_scope", String.class));
    }

    Map<String, String> backup() {
        return jdbc.query("SELECT id, permission FROM " + OrganizationPermissionUpgrade.ROW_RULES_BACKUP,
                (row, index) -> Map.entry(row.getString(1), row.getString(2))).stream()
                .collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue));
    }

    static String json(String text) {
        return text.replace('\'', '"');
    }

    /** The shares of the 4.0 switch, and the preset grant of each of the two 4.0 roots. */
    static final Set<String> SHARED = Set.of("position:head -> subtree:sales", "position:deputy -> subtree:sales",
            "subtree:sales -> self_descendants", "subtree:ops -> self_descendants");

    @Test
    void aFourPointZeroDatabaseReachesTheFinalStructureOnce() {
        fourPointZero();
        rule("legacy", 1, LEGACY);
        List<Map<String, Object>> grants = jdbc.queryForList("SELECT * FROM sys_org_role_grant ORDER BY id");

        assertEquals(1, upgrade().upgrade());

        assertEquals(SHARED, scopes());
        assertFalse(tableExists("sys_post_managed_org_rows"));
        assertEquals(2, count("SELECT COUNT(*) FROM sys_post_managed_org_rows_migrated"));
        assertEquals(Map.of("legacy", LEGACY), backup());
        // Every membership stays, equal and unlocked, in the final columns; role grants are untouched.
        Set<String> columns = membershipColumns();
        assertTrue(columns.contains("locked"), columns.toString());
        assertFalse(columns.contains("primary_org"), columns.toString());
        assertEquals(Set.of("u1:sales:0", "u1:ops:0", "u2:east:0", "u3:sales:0"), Set.copyOf(jdbc.queryForList(
                "SELECT user_id || ':' || org_id || ':' || locked FROM sys_org_membership", String.class)));
        assertEquals(grants, jdbc.queryForList("SELECT * FROM sys_org_role_grant ORDER BY id"));

        // A restart, with a new instance, changes nothing: rewritten conditions are not escaped again.
        String once = permission("legacy");
        assertEquals(-1, upgrade().upgrade());
        assertEquals(SHARED, scopes());
        assertEquals(once, permission("legacy"));
    }

    @Test
    void eachRootOfEachDomainGetsThePresetGrantOnceAndADomainWithoutOrganizationsNone() {
        fourPointZero();
        new SysDomainDaoJdbcImpl(jdbc).insert(new SysDomain("B", "B", ""));
        new SysDomainDaoJdbcImpl(jdbc).insert(new SysDomain("C", "C", ""));
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('bRoot', 'B', '0', 'B', 0)");
        jdbc.update("INSERT INTO sys_org_unit (id, domain_id, parent_id, name, sort) VALUES ('bChild', 'B', 'bRoot', 'B1', 0)");

        upgrade().upgrade();
        Set<String> presets = Set.copyOf(jdbc.queryForList("SELECT domain_id || ':' || grant_type || ':' || source_id "
                + "FROM sys_org_grant_scope WHERE scope_type = 'self_descendants' AND target_id IS NULL "
                + "AND user_id IS NULL", String.class));
        assertEquals(Set.of("A:subtree:sales", "A:subtree:ops", "B:subtree:bRoot"), presets);

        // A deleted preset stays deleted: the upgrade does not run again.
        jdbc.update("DELETE FROM sys_org_grant_scope WHERE scope_type = 'self_descendants'");
        assertEquals(-1, upgrade().upgrade());
        assertEquals(0, count("SELECT COUNT(*) FROM sys_org_grant_scope WHERE scope_type = 'self_descendants'"));
    }

    @Test
    void theHolderStillSeesTheSameOrganizationGrantedRolesOfTheSameSubtreeMembers() {
        fourPointZero();
        upgrade().upgrade();
        OrganizationSvcImpl organization = new OrganizationSvcImpl(new SysOrgUnitDaoJdbcImpl(jdbc),
                new SysOrgMembershipDaoJdbcImpl(jdbc), new SysOrgPositionDaoJdbcImpl(jdbc),
                new SysOrgPositionAssignmentDaoJdbcImpl(jdbc), new SysOrgRoleGrantDaoJdbcImpl(jdbc), null,
                new SysOrgGrantScopeDaoJdbcImpl(jdbc), new SysUserDaoJdbcImpl(jdbc), new SysRoleDaoJdbcImpl(jdbc),
                new DomainMembershipSvc(new SysDomainMembershipDaoJdbcImpl(jdbc), new SysDomainDaoJdbcImpl(jdbc),
                        new SysUserDaoJdbcImpl(jdbc)), transactions, jdbc);
        List<OrganizationShareView> shares = organization.getUserAuthorization("u1", "A").shares();
        OrganizationShareView head = new OrganizationShareView("position", "head", "sales", "subtree", "sales", null);
        // The preset grant reaches u1 through both roots, each taken at u1's own organization there.
        OrganizationShareView belowSales = new OrganizationShareView("subtree", "sales", "sales", "self_descendants", "sales", null);
        OrganizationShareView belowOps = new OrganizationShareView("subtree", "ops", "ops", "self_descendants", "ops", null);
        assertEquals(Set.of(head, belowSales, belowOps), Set.copyOf(shares));
        Map<OrganizationShareView, Map<String, Set<String>>> contributors = organization
                .getSharedGrantCoverages(shares, "A").stream()
                .collect(Collectors.toMap(SharedScopeCoverage::share, SharedScopeCoverage::contributorsByRole));
        // As the switch did: every organization-granted role of the Sales subtree members, each with its members.
        // u1's Ops membership lies outside the subtree and does not bring rOp.
        assertEquals(Map.of("rStaff", Set.of("u1", "u2", "u3"), "rMgr", Set.of("u1")), contributors.get(head));
        assertEquals(Map.of("rStaff", Set.of("u2")), contributors.get(belowSales));
        assertEquals(Map.of(), contributors.get(belowOps));
    }

    void assertUnchanged() {
        assertTrue(tableExists("sys_post_managed_org_rows"));
        assertFalse(tableExists("sys_post_managed_org_rows_migrated"));
        assertFalse(tableExists(OrganizationPermissionUpgrade.ROW_RULES_BACKUP));
        Set<String> columns = membershipColumns();
        assertTrue(columns.contains("primary_org"), columns.toString());
        assertFalse(columns.contains("locked"), columns.toString());
        assertEquals(Set.of(), scopes());
    }

    @Test
    void stopsWithoutChangesWhileAnAssigneeIsNotAMemberOfThePositionsOrganization() {
        fourPointZero();
        rule("legacy", 1, LEGACY);
        jdbc.update("INSERT INTO sys_org_position_assignment (id, domain_id, position_id, user_id) VALUES ('a2', 'A', 'clerk', 'u2')");
        IllegalStateException error = assertThrows(IllegalStateException.class, upgrade()::upgrade);
        assertTrue(error.getMessage().contains("A / clerk (clerk) / u2"), error.getMessage());
        assertUnchanged();
        assertEquals(LEGACY, permission("legacy"));
    }

    @Test
    void aFailureAfterARealRewriteRollsTheWholeUpgradeBack() {
        fourPointZero();
        rule("first", 1, LEGACY);
        rule("second", 1, LEGACY.replace("owner", "creator"));
        // Whichever row comes first is really rewritten inside the transaction, after the shares and the rename;
        // the second rewrite then fails.
        List<String> writtenBeforeFailure = new java.util.ArrayList<>();
        JdbcTemplate failingSecondUpdate = new JdbcTemplate(dataSource) {
            @Override
            public int update(String sql, Object... args) {
                if (!sql.startsWith("UPDATE sys_data_permission")) return super.update(sql, args);
                if (!writtenBeforeFailure.isEmpty()) throw new IllegalStateException("injected failure");
                int updated = super.update(sql, args);
                writtenBeforeFailure.add(queryForObject("SELECT permission FROM sys_data_permission WHERE id = ?",
                        String.class, args[1]));
                return updated;
            }
        };

        assertThrows(IllegalStateException.class, () -> upgrade(failingSecondUpdate).upgrade());

        assertEquals(1, writtenBeforeFailure.size());
        assertTrue(writtenBeforeFailure.getFirst().contains("{{account.userName}}"), writtenBeforeFailure.getFirst());
        assertUnchanged();
        assertEquals(LEGACY, permission("first"));
        assertEquals(LEGACY.replace("owner", "creator"), permission("second"));

        assertEquals(2, upgrade().upgrade(), "the next startup upgrades from the untouched originals");
        assertEquals(JSON.parseObject(MOVED), JSON.parseObject(permission("first")));
        assertEquals(SHARED, scopes());
    }

    @Test
    void aDatabaseCreatedByThisVersionHasNothingToUpgrade() {
        for (Class<? extends Entity> table : List.of(SysOrgMembership.class, SysOrgPosition.class,
                SysOrgPositionAssignment.class, SysOrgGrantScope.class, SysDataPermission.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(table).ddl());
        }
        rule("current", 1, MOVED);
        Set<String> columns = membershipColumns();
        assertTrue(columns.contains("locked") && !columns.contains("primary_org"), columns.toString());

        assertEquals(-1, upgrade().upgrade());

        assertEquals(MOVED, permission("current"), "a condition in the current syntax is never escaped again");
        assertFalse(tableExists(OrganizationPermissionUpgrade.ROW_RULES_BACKUP));
        assertEquals(columns, membershipColumns());
        assertEquals(Set.of(), scopes());
    }

    /** 4.0 references: only the principal source, whose built-in id and name read the account. */
    static final String LEGACY = json("{'operator':'logic','or':["
            + "{'field':'owner','operator':'=','value':{'source':'principal','attribute':'name'}},"
            + "{'field':'region','operator':'=','value':{'source':'principal','attribute':'region'}},"
            + "{'operator':'logic','and':["
            + "{'field':'region','operator':'in','value':{'source':'principal','attribute':'区域'}},"
            + "{'field':'owner','operator':'=','value':{'source':'principal','attribute':'id'}},"
            + "{'field':'owner','operator':'in','value':{'source':'principal','attribute':'name'}},"
            + "{'field':'supporters','operator':'in','value':{'source':'principal','attribute':'a}b'}}]}]}");
    static final String MOVED = json("{'operator':'logic','or':["
            + "{'field':'owner','operator':'=','value':'{{account.userName}}'},"
            + "{'field':'region','operator':'in','value':'{{principal.region}}'},"
            + "{'operator':'logic','and':["
            + "{'field':'region','operator':'in','value':'{{principal.区域}}'},"
            + "{'field':'owner','operator':'=','value':'{{account.id}}'},"
            + "{'field':'owner','operator':'in','value':['{{account.userName}}']},"
            + "{'field':'supporters','operator':'in','value':'{{principal.a\\\\}b}}'}]}]}");
    /** Fixed text that the new syntax would otherwise read as references or escapes. */
    static final String LITERAL = json("{'operator':'logic','and':["
            + "{'field':'owner','operator':'=','value':'{{account.userName}}'},"
            + "{'field':'supporters','operator':'like','value':'%\\\\{x}%'},"
            + "{'field':'region','operator':'in','value':['{{a','b\\\\\\\\']}]}");
    static final String PLAIN = json("{'operator':'logic','and':[{'field':'region','operator':'=','value':'华东'}]}");

    @Test
    void movesObjectReferencesWithTheSameEffectAndEscapesLookalikeText() throws Exception {
        fourPointZero();
        rule("legacy", 1, LEGACY);
        rule("literal", 1, LITERAL);
        rule("plain", 1, PLAIN);
        // A column rule is never a row condition, even if its text looks like one.
        rule("columns", 2, "{\"{{account.id}}\":1}");

        assertEquals(2, upgrade().upgrade());

        assertEquals(JSON.parseObject(MOVED), JSON.parseObject(permission("legacy")));
        assertEquals(PLAIN, permission("plain"));
        assertEquals("{\"{{account.id}}\":1}", permission("columns"));
        // The rewritten fixed condition reads back, through the current parser, as exactly the original text.
        ParameterizedRowPermissionSvc rules = OrganizationWorld.staffed().rowRules;
        JSONObject bound = rules.resolve("p", "lead", permission("literal"), Set.of(), "A",
                new io.ontomato.dataengine.service.sys.impl.DerivedAttributeReads()).toJSONObject();
        assertEquals(JSON.parseObject(LITERAL), bound);
        assertEquals(Map.of("legacy", LEGACY, "literal", LITERAL, "plain", PLAIN), backup());
    }

    @Test
    void anObjectValueThatIsNoFourPointZeroReferenceStopsTheUpgradeNamingTheRule() throws Exception {
        for (String bad : List.of(
                "{'field':'owner','operator':'like','value':{'source':'principal','attribute':'region'}}",
                // The account source never existed in 4.0.
                "{'field':'owner','operator':'=','value':{'source':'account','attribute':'userName'}}")) {
            schema();
            fourPointZero();
            rule("good", 1, LEGACY);
            rule("bad", 1, json("{'operator':'logic','and':[" + bad + "]}"));

            IllegalStateException error = assertThrows(IllegalStateException.class, () -> upgrade().upgrade());

            assertTrue(error.getMessage().contains("bad"), error.getMessage());
            assertEquals(LEGACY, permission("good"));
            assertUnchanged();
        }
    }

    /**
     * Fixed conditions saved in 4.0 with an escape key, which 4.0 accepted and never read, mapped to the rows that
     * 4.0 returned for the condition alone, that is without the key.
     */
    static final Map<String, Set<String>> FOUR_POINT_ZERO_ESCAPE = Map.of(
            // Legal escape characters that would now change the match: ! would make _ literal (matching L9 only),
            // a would make the second _ literal (narrowing, so its negation would widen).
            "{'field':'supporters','operator':'like','value':'%a!_b%','escape':'!'}", Set.of(),
            "{'field':'supporters','operator':'like','value':'%a_b%','escape':'a'}", Set.of("L8", "L9"),
            // Shapes the new DSL rejects; 4.0 ignored them the same way.
            "{'field':'supporters','operator':'like','value':'%a_b%','escape':''}", Set.of("L8", "L9"),
            "{'field':'supporters','operator':'like','value':'%a_b%','escape':'!!'}", Set.of("L8", "L9"),
            "{'field':'supporters','operator':'like','value':'%a_b%','escape':1}", Set.of("L8", "L9"),
            "{'field':'region','operator':'=','value':'华东','escape':'!'}", Set.of("L1", "L2"));

    @Test
    void anEscapeKeySavedIn40StaysWithoutEffect() throws Exception {
        fourPointZero();
        List<String> legacy = List.copyOf(FOUR_POINT_ZERO_ESCAPE.keySet());
        for (int i = 0; i < legacy.size(); i++) {
            rule("e" + i, 1, json("{'operator':'logic','and':[" + legacy.get(i) + "]}"));
            rule("n" + i, 1, json("{'operator':'logic','not':[" + legacy.get(i) + "]}"));
        }

        upgrade().upgrade();

        Map<String, String> backup = backup();
        java.util.function.Consumer<OrganizationWorld> none = w -> {};
        for (int i = 0; i < legacy.size(); i++) {
            String leaf = legacy.get(i);
            JSONObject withoutKey = JSON.parseObject(json(leaf));
            withoutKey.remove("escape");
            for (String kind : List.of("and", "not")) {
                String id = ("and".equals(kind) ? "e" : "n") + i;
                String fourPointZero = "{\"operator\":\"logic\",\"" + kind + "\":[" + withoutKey.toJSONString() + "]}";
                Set<String> before = ParameterizedRowConditionExecutionTest.ids(
                        ParameterizedRowConditionExecutionTest.granted(fourPointZero, none));
                Set<String> after = ParameterizedRowConditionExecutionTest.ids(
                        ParameterizedRowConditionExecutionTest.granted(permission(id), none));
                assertEquals(before, after, kind + " " + leaf + " -> " + permission(id));
                assertFalse(permission(id).contains("escape"), permission(id));
                assertTrue(backup.get(id).contains("\"escape\""), "the original keeps its key: " + backup.get(id));
            }
            assertEquals(FOUR_POINT_ZERO_ESCAPE.get(leaf), ParameterizedRowConditionExecutionTest.ids(
                    ParameterizedRowConditionExecutionTest.granted(permission("e" + i), none)), leaf);
        }
    }

    /** What 4.0 executed for each reference, for emp3 (userName 甲) holding regions 华东 and 华南. */
    static final Map<String, String> FOUR_POINT_ZERO = Map.of(
            "{'field':'region','operator':'=','value':{'source':'principal','attribute':'region'}}",
            "{'field':'region','operator':'in','value':['华东','华南']}",
            "{'field':'region','operator':'in','value':{'source':'principal','attribute':'region'}}",
            "{'field':'region','operator':'in','value':['华东','华南']}",
            "{'field':'owner','operator':'=','value':{'source':'principal','attribute':'name'}}",
            "{'field':'owner','operator':'=','value':'甲'}",
            "{'field':'owner','operator':'in','value':{'source':'principal','attribute':'name'}}",
            "{'field':'owner','operator':'in','value':['甲']}",
            // 4.0 read only source and attribute; a key saved beside them changed nothing.
            "{'field':'region','operator':'in','value':{'source':'principal','attribute':'region','label':'负责区域'}}",
            "{'field':'region','operator':'in','value':['华东','华南']}");

    @Test
    void rewrittenReferencesReturnTheRowsFourPointZeroReturned() throws Exception {
        fourPointZero();
        List<String> legacy = List.copyOf(FOUR_POINT_ZERO.keySet());
        for (int i = 0; i < legacy.size(); i++) {
            rule("r" + i, 1, json("{'operator':'logic','and':[" + legacy.get(i) + "]}"));
        }
        upgrade().upgrade();

        java.util.function.Consumer<OrganizationWorld> twoRegions = ParameterizedRowConditionExecutionTest.regions("华东", "华南");
        for (int i = 0; i < legacy.size(); i++) {
            Set<String> before = ParameterizedRowConditionExecutionTest.ids(ParameterizedRowConditionExecutionTest.granted(
                    json("{'operator':'logic','and':[" + FOUR_POINT_ZERO.get(legacy.get(i)) + "]}"), twoRegions));
            Set<String> after = ParameterizedRowConditionExecutionTest.ids(
                    ParameterizedRowConditionExecutionTest.granted(permission("r" + i), twoRegions));
            assertFalse(before.isEmpty(), legacy.get(i));
            assertEquals(before, after, legacy.get(i) + " -> " + permission("r" + i));
        }
    }
}
