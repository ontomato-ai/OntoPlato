package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

import java.lang.reflect.Field;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Supplier;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.MapperFeature;
import com.fasterxml.jackson.databind.json.JsonMapper;

import io.ontomato.dataengine.identity.spi.DirectorySnapshot;
import org.springframework.transaction.support.TransactionTemplate;

import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.sys.IdentityPluginSyncRunDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.SyncRunRecord;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantRecipient;
import io.ontomato.dataengine.service.sys.impl.DomainIdentityContractTest;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.OrganizationSvcImpl;
import io.ontomato.dataengine.test.PseudoTransactionManager;
import io.ontomato.dataengine.service.sys.impl.RoleSvcImpl;
import io.ontomato.dataengine.util.SystemUtils;

class DirectorySyncEngineTest {

    private static final Clock FIXED_CLOCK = Clock.fixed(Instant.parse("2026-12-01T10:00:00Z"), ZoneOffset.UTC);

    private final PlatformEvents platformEvents = mock(PlatformEvents.class);

    @Test
    void wholeTreeSyncMatchesDirectorySemanticsPreservesLocksAndHandlesDepartures() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        OrganizationSvcImpl orgSvc = readField(f, "organization");
        DomainMembershipSvc memberships = readField(f, "memberships");
        SysDomainMembershipDao memberDao = readField(f, "memberDao");
        RoleSvcImpl roleSvc = readField(f, "roleSvc");

        // Create root org in domain A; leave domain B without root org to verify missing-root domain error.
        String rootA = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("Acme Corp").parentId(SystemUtils.ROOT_PARENT_ID).build(), "A");
        String oldDept = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("旧部门").parentId(rootA).build(), "A");
        String oldSubDept = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("旧子组").parentId(oldDept).build(), "A");
        String lockedDept = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("专项组").parentId(rootA).build(), "A");

        // alice is in oldDept (unlocked), oldSubDept (locked=1, will cascade-delete with oldDept), and lockedDept (locked=1, survives in snapshot).
        orgSvc.saveMembership("alice", oldDept, "A");
        orgSvc.saveMembership("alice", oldSubDept, "A");
        orgSvc.setMembershipLocked("alice", oldSubDept, true, "A");
        orgSvc.saveMembership("alice", lockedDept, "A");
        orgSvc.setMembershipLocked("alice", lockedDept, true, "A");
        // Attach a position, an owned grant, and an external shared scope onto the disappearing oldDept subtree.
        String oldPos = orgSvc.savePosition(new OrganizationSvc.PositionDraft(null, oldSubDept, "旧主管", "", Set.of("alice")), "A");
        orgSvc.saveGrant(new GrantDraft(null, new GrantRecipient("organization", oldSubDept), Set.of("role-a"), Set.of()), "A");
        orgSvc.saveGrant(new GrantDraft(null, new GrantRecipient("organization", lockedDept), Set.of("role-a"),
                Set.of(new OrganizationSvc.GrantScope("organization", oldDept, null),
                        new OrganizationSvc.GrantScope("position", oldPos, null))), "A");

        // Add two employees with the same userName ("同名") and one uniquely named departed employee ("离职员工") in A.
        SysUser dup1 = makeUser("dup1", "同名");
        SysUser dup2 = makeUser("dup2", "同名");
        SysUser departed = makeUser("dep-u", "离职员工");
        SysUser disabled = makeUser("dis-u", "停用员工");
        f.userDao.insert(dup1);
        f.userDao.insert(dup2);
        f.userDao.insert(departed);
        f.userDao.insert(disabled);
        memberships.add("dup1", "A", false);
        memberships.add("dup2", "A", false);
        memberships.add("dep-u", "A", false);
        memberships.add("dis-u", "A", false);
        disabled.setEnable(0);

        String snapshotJson = """
                {
                  "snapshotId": "snap-hr-1",
                  "generatedAt": "2026-12-01T10:00:00Z",
                  "domains": [
                    {
                      "domainId": "A",
                      "managedScope": {
                        "rootOrgPaths": [[]],
                        "managedAttributeKeys": [],
                        "absencePolicy": "ignore"
                      },
                      "organizations": [
                        { "path": ["研发中心", "平台组"] },
                        { "path": ["空部门"] },
                        { "path": ["专项组"] }
                      ],
                      "members": [
                        {
                          "loginCode": "alice",
                          "profile": { "userName": "不应覆盖的Alice" },
                          "orgPaths": [["研发中心", "平台组"]]
                        },
                        {
                          "loginCode": "new-emp",
                          "profile": { "userName": "新同事", "email": "new@corp.example" },
                          "orgPaths": [["研发中心", "平台组"]]
                        },
                        {
                          "loginCode": "root-direct",
                          "profile": { "userName": "根组织直属" },
                          "orgPaths": [[]]
                        },
                        {
                          "loginCode": "admin-a",
                          "profile": { "userName": "Admin" },
                          "orgPaths": [["研发中心"]]
                        },
                        {
                          "loginCode": "dis-u",
                          "profile": { "userName": "停用员工" },
                          "orgPaths": [["研发中心"]]
                        }
                      ]
                    },
                    {
                      "domainId": "B",
                      "managedScope": {
                        "rootOrgPaths": [[]],
                        "managedAttributeKeys": [],
                        "absencePolicy": "ignore"
                      },
                      "organizations": [{ "path": ["研发中心"] }],
                      "members": []
                    }
                  ],
                  "globalDepartures": [
                    { "matchBy": "USER_NAME", "userName": "离职员工" },
                    { "matchBy": "USER_NAME", "userName": "同名" },
                    { "matchBy": "LOGIN_CODE", "loginCode": "admin-a" }
                  ]
                }
                """;

        IdentityPluginConfig plugin = new IdentityPluginConfig(
                "uino-dir", true, 10,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A", "B"), true, false), Map.of());
        List<SyncRunRecord> persistedRuns = new ArrayList<>();
        IdentityPluginSyncRunDao runDao = mock(IdentityPluginSyncRunDao.class);
        doAnswer(inv -> { persistedRuns.add(inv.getArgument(0)); return null; }).when(runDao).save(any());
        AuditLogDao auditLogDao = mock(AuditLogDao.class);

        DirectorySyncEngine engine = new DirectorySyncEngine(
                registry(plugin, () -> snapshot(snapshotJson)),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, orgSvc, platformEvents,
                new TransactionTemplate(new PseudoTransactionManager()),
                auditLogDao, runDao, FIXED_CLOCK);

        // 1. Preview computes exact counts with ZERO writes to domain orgs/users/audit.
        var preview = engine.preview("uino-dir", "MANUAL", "superAdmin");
        assertEquals("PREVIEW", preview.mode());
        assertEquals("PARTIAL", preview.status());
        assertEquals(1, preview.globalAccountsDeleted());
        var prevA = preview.domains().get(0);
        assertEquals("SUCCESS", prevA.status());
        assertEquals(3, prevA.organizationsCreated()); // 研发中心, 平台组, 空部门
        assertEquals(2, prevA.organizationsDeleted()); // 旧部门, 旧子组
        assertEquals(2, prevA.accountsCreated());      // new-emp, root-direct
        assertEquals(2, prevA.accountsJoined());       // new-emp, root-direct
        assertEquals(3, prevA.membershipsChanged());   // alice + new-emp + root-direct
        assertEquals("FAILED", preview.domains().get(1).status()); // domain B missing root org
        assertTrue(preview.domains().get(1).error().contains("no root organization"));
        assertNull(f.userSvc.findAccount("new-emp"), "Preview must not write accounts");
        assertNotNull(f.userDao.getById("dep-u"), "Preview must not delete departed accounts");
        assertTrue(orgSvc.getSnapshot("A").units().stream().anyMatch(u -> oldDept.equals(u.getId())),
                "Preview must not delete absent organizations");
        verifyNoInteractions(auditLogDao);

        // 2. Sync applies exact same mutations, keeps locked dept, deletes absent orgs bottom-up, preserves alice's stored profile.
        var sync = engine.sync("uino-dir", "MANUAL", "superAdmin");
        assertEquals("SYNC", sync.mode());
        assertEquals("PARTIAL", sync.status());
        assertEquals(1, sync.globalAccountsDeleted());
        assertEquals(3, sync.domains().get(0).organizationsCreated());
        assertEquals(2, sync.domains().get(0).organizationsDeleted());
        assertEquals(2, sync.domains().get(0).accountsCreated());
        assertEquals(2, sync.domains().get(0).accountsJoined());
        assertEquals(3, sync.domains().get(0).membershipsChanged());
        assertEquals("FAILED", sync.domains().get(1).status());

        // alice keeps her original userName, keeps surviving lockedDept, moved from oldDept to 平台组, and oldSubDept's locked membership was cascaded away.
        assertEquals("alice", f.userDao.getById("alice").getUserName());
        var snapA = orgSvc.getSnapshot("A");
        assertTrue(snapA.units().stream().noneMatch(u -> oldDept.equals(u.getId()) || oldSubDept.equals(u.getId())),
                "Absent managed organizations and their descendants must be deleted");
        assertTrue(snapA.units().stream().anyMatch(u -> rootA.equals(u.getId())), "Domain root must never be deleted");
        assertTrue(snapA.positions().stream().noneMatch(p -> oldPos.equals(p.getId())));
        assertTrue(snapA.assignments().stream().noneMatch(a -> oldPos.equals(a.getPositionId())));
        assertTrue(snapA.roleGrants().stream().noneMatch(g -> oldSubDept.equals(g.getSourceId())));
        assertTrue(snapA.grantScopes().stream().noneMatch(s -> oldDept.equals(s.getTargetId()) || oldPos.equals(s.getTargetId())));
        assertTrue(snapA.roleGrants().stream().anyMatch(g -> lockedDept.equals(g.getSourceId())),
                "Surviving organization keeps its own role grant");
        String platformOrgId = snapA.units().stream().filter(u -> "平台组".equals(u.getName())).findFirst().orElseThrow().getId();
        Set<String> aliceOrgs = snapA.memberships().stream()
                .filter(m -> "alice".equals(m.getUserId())).map(m -> m.getOrgId()).collect(java.util.stream.Collectors.toSet());
        assertEquals(Set.of(lockedDept, platformOrgId), aliceOrgs);

        // root-direct is placed directly in the domain root organization.
        var rootDirect = f.userSvc.findAccount("root-direct");
        assertNotNull(rootDirect);
        Set<String> rootDirectOrgs = snapA.memberships().stream()
                .filter(m -> rootDirect.id().equals(m.getUserId())).map(m -> m.getOrgId()).collect(java.util.stream.Collectors.toSet());
        assertEquals(Set.of(rootA), rootDirectOrgs);

        // new-emp created with profile & empty password.
        var created = f.userSvc.findAccount("new-emp");
        assertNotNull(created);
        assertEquals("新同事", created.userName());
        assertEquals("", f.userDao.getById(created.id()).getLoginPasswd());

        // Ambiguous userName ("同名") and built-in admin ("admin-a") are skipped; unique departed ("dep-u") deleted.
        assertNull(f.userDao.getById("dep-u"));
        assertEquals(1, f.userDao.getById("dup1").getActive());
        assertEquals(1, f.userDao.getById("dup2").getActive());
        assertEquals(1, f.userDao.getById("admin-a").getActive());
        assertEquals(0, f.userDao.getById("dis-u").getEnable());
        assertTrue(sync.skipped().stream().anyMatch(s -> "同名".equals(s.who())));
        verify(auditLogDao, times(1)).save(any(AuditLog.class), eq("A"));
        assertEquals(2, persistedRuns.size());
    }

    @Test
    void subtreeSyncEnforcesRevokeDomainWithOutsideOrgPreservationAttributesAndRoleGrantWarnings() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        OrganizationSvcImpl orgSvc = readField(f, "organization");
        DomainMembershipSvc memberships = readField(f, "memberships");
        SysDomainMembershipDao memberDao = readField(f, "memberDao");
        RoleSvcImpl roleSvc = readField(f, "roleSvc");

        String rootA = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("大学").parentId(SystemUtils.ROOT_PARENT_ID).build(), "A");
        String manualOrg = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("手工维护组").parentId(rootA).build(), "A");
        String collegeRoot = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("学院版").parentId(rootA).build(), "A");
        String oldLawOrg = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("法学院").parentId(collegeRoot).build(), "A");
        String legacyRoot = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("历史迁移").parentId(rootA).build(), "A");

        // Grant subtree role on "学院版" so "学院版/法学院" and "学院版/计算机学院" are covered,
        // while "完整版" has NO role grant -> reported in orgsWithoutRoleGrants.
        orgSvc.saveGrant(new GrantDraft(
                null, new GrantRecipient("subtree", collegeRoot), Set.of("role-a"), Set.of()), "A");

        // Prepare 4 users in domain A:
        // 1. "alice" (in snapshot): currently in manualOrg + oldLawOrg + legacyRoot; has manual attr "手工标签" and managed attr "学院".
        orgSvc.saveMembership("alice", manualOrg, "A");
        orgSvc.saveMembership("alice", oldLawOrg, "A");
        orgSvc.saveMembership("alice", legacyRoot, "A");
        f.userSvc.replacePermissionAttributes("alice", Map.of("手工标签", List.of("保留"), "学院", List.of("旧值")), "A");

        // 2. "absent-pure": absent from snapshot, ONLY in oldLawOrg (unlocked) -> domain membership revoked!
        SysUser absentPure = makeUser("absent-pure", "纯缺席");
        f.userDao.insert(absentPure);
        memberships.add("absent-pure", "A", false);
        memberships.add("absent-pure", "B", false);
        orgSvc.saveMembership("absent-pure", oldLawOrg, "A");

        // 3. "absent-mixed": absent from snapshot, in oldLawOrg (unlocked) AND manualOrg (outside managedScope!)
        // Per #669 #1: must keep domain membership & manualOrg, remove oldLawOrg, clear managed attr "学院", keep manual attr "手工标签"!
        SysUser absentMixed = makeUser("absent-mixed", "混合缺席");
        f.userDao.insert(absentMixed);
        memberships.add("absent-mixed", "A", false);
        orgSvc.saveMembership("absent-mixed", oldLawOrg, "A");
        orgSvc.saveMembership("absent-mixed", manualOrg, "A");
        f.userSvc.replacePermissionAttributes("absent-mixed", Map.of("手工标签", List.of("保留"), "学院", List.of("法学院")), "A");

        // 4. "absent-locked-surviving": absent from snapshot, locked in surviving anchor collegeRoot -> kept in domain & org!
        SysUser absentLocked = makeUser("absent-locked", "锁定缺席");
        f.userDao.insert(absentLocked);
        memberships.add("absent-locked", "A", false);
        orgSvc.saveMembership("absent-locked", collegeRoot, "A");
        orgSvc.setMembershipLocked("absent-locked", collegeRoot, true, "A");

        // 5. "absent-locked-vanished": absent from snapshot, locked ONLY in vanishing oldLawOrg ->
        // keeps domain membership in this run (absence check runs before org cascade), while oldLawOrg & its locked membership are deleted.
        SysUser absentLockedVanished = makeUser("absent-locked-vanished", "消失组织锁定缺席");
        f.userDao.insert(absentLockedVanished);
        memberships.add("absent-locked-vanished", "A", false);
        orgSvc.saveMembership("absent-locked-vanished", oldLawOrg, "A");
        orgSvc.setMembershipLocked("absent-locked-vanished", oldLawOrg, true, "A");

        String snapshotJson = """
                {
                  "snapshotId": "snap-cas-1",
                  "domains": [
                    {
                      "domainId": "A",
                      "managedScope": {
                        "rootOrgPaths": [["完整版"], ["学院版"], ["历史迁移"]],
                        "managedAttributeKeys": ["学院"],
                        "absencePolicy": "revoke_domain"
                      },
                      "organizations": [
                        { "path": ["完整版"] },
                        { "path": ["学院版", "计算机学院"] }
                      ],
                      "members": [
                        {
                          "loginCode": "alice",
                          "profile": { "userName": "Alice" },
                          "orgPaths": [["学院版", "计算机学院"]],
                          "attributes": { "学院": ["计算机学院"] }
                        }
                      ]
                    }
                  ]
                }
                """;

        IdentityPluginConfig plugin = new IdentityPluginConfig(
                "campus-cas", true, 10,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, true), Map.of());

        DirectorySyncEngine engine = new DirectorySyncEngine(
                registry(plugin, () -> snapshot(snapshotJson)),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, orgSvc, platformEvents,
                new TransactionTemplate(new PseudoTransactionManager()),
                null, null, FIXED_CLOCK);

        var sync = engine.sync("campus-cas", "MANUAL", "superAdmin");
        assertEquals("SUCCESS", sync.status());
        var dom = sync.domains().getFirst();
        assertEquals(2, dom.organizationsCreated()); // 完整版, 计算机学院
        assertEquals(1, dom.organizationsDeleted()); // 法学院 (legacyRoot is an existing scope anchor and is preserved)
        assertEquals(1, dom.domainMembershipsRevoked()); // ONLY absent-pure
        assertEquals(List.of(List.of("完整版")), dom.orgsWithoutRoleGrants(),
                "Only 完整版 lacks a covering role grant; 学院版/计算机学院 is covered by subtree grant on 学院版");

        var snapA = orgSvc.getSnapshot("A");
        assertTrue(snapA.units().stream().anyMatch(u -> manualOrg.equals(u.getId())), "Outside-scope org must stay");
        assertTrue(snapA.units().stream().anyMatch(u -> legacyRoot.equals(u.getId())), "Existing scope anchor must stay");
        assertTrue(snapA.units().stream().noneMatch(u -> oldLawOrg.equals(u.getId())), "Absent child under anchor must be deleted");
        String csOrgId = snapA.units().stream().filter(u -> "计算机学院".equals(u.getName())).findFirst().orElseThrow().getId();

        // alice: manualOrg kept (outside scope), oldLawOrg & legacyRoot replaced by csOrgId; manual attr kept, managed attr updated.
        Set<String> aliceOrgs = snapA.memberships().stream()
                .filter(m -> "alice".equals(m.getUserId())).map(m -> m.getOrgId()).collect(java.util.stream.Collectors.toSet());
        assertEquals(Set.of(manualOrg, csOrgId), aliceOrgs);
        var aliceAttrs = f.userSvc.getPermissionAttributes(List.of("alice"), "A").get("alice");
        assertEquals(List.of("保留"), aliceAttrs.get("手工标签"));
        assertEquals(List.of("计算机学院"), aliceAttrs.get("学院"));

        // absent-pure: revoked from domain A, still active in domain B!
        assertNull(memberships.get("absent-pure", "A"));
        assertNotNull(memberships.get("absent-pure", "B"));

        // absent-mixed (#669 #1): domain A membership KEPT, manualOrg KEPT, oldLawOrg REMOVED, managed attr cleared, manual attr kept!
        assertNotNull(memberships.get("absent-mixed", "A"));
        Set<String> mixedOrgs = snapA.memberships().stream()
                .filter(m -> "absent-mixed".equals(m.getUserId())).map(m -> m.getOrgId()).collect(java.util.stream.Collectors.toSet());
        assertEquals(Set.of(manualOrg), mixedOrgs);
        var mixedAttrs = f.userSvc.getPermissionAttributes(List.of("absent-mixed"), "A").get("absent-mixed");
        assertEquals(List.of("保留"), mixedAttrs.get("手工标签"));
        assertFalse(mixedAttrs.containsKey("学院") && !mixedAttrs.get("学院").isEmpty());

        // absent-locked: domain A membership & locked surviving collegeRoot KEPT!
        assertNotNull(memberships.get("absent-locked", "A"));
        Set<String> lockedOrgs = snapA.memberships().stream()
                .filter(m -> "absent-locked".equals(m.getUserId())).map(m -> m.getOrgId()).collect(java.util.stream.Collectors.toSet());
        assertEquals(Set.of(collegeRoot), lockedOrgs);

        // absent-locked-vanished: domain membership kept in this run, while vanished oldLawOrg & its locked membership are gone.
        assertNotNull(memberships.get("absent-locked-vanished", "A"));
        assertTrue(snapA.memberships().stream().noneMatch(m -> "absent-locked-vanished".equals(m.getUserId())));
    }

    @Test
    void emptyMemberOrgPathRequiresWholeTreeManagedScope() {
        DirectorySnapshot allowed = snapshot("""
                {
                  "snapshotId": "snap-root-member-ok",
                  "domains": [{
                    "domainId": "A",
                    "managedScope": { "rootOrgPaths": [[]], "managedAttributeKeys": [], "absencePolicy": "ignore" },
                    "organizations": [],
                    "members": [{ "loginCode": "ceo", "orgPaths": [[]] }]
                  }]
                }
                """);
        assertDoesNotThrow(() -> DirectorySnapshotValidator.validate(allowed, Set.of("A")));

        DirectorySnapshot rejectedSubtree = snapshot("""
                {
                  "snapshotId": "snap-root-member-bad",
                  "domains": [{
                    "domainId": "A",
                    "managedScope": { "rootOrgPaths": [["WeCom"]], "managedAttributeKeys": [], "absencePolicy": "ignore" },
                    "organizations": [],
                    "members": [{ "loginCode": "ceo", "orgPaths": [[]] }]
                  }]
                }
                """);
        assertEquals("SOURCE_VALIDATION_FAILED",
                assertThrows(IdentityPluginException.class,
                        () -> DirectorySnapshotValidator.validate(rejectedSubtree, Set.of("A"))).errorCode());

        DirectorySnapshot rejectedOrgEmpty = snapshot("""
                {
                  "snapshotId": "snap-org-empty-bad",
                  "domains": [{
                    "domainId": "A",
                    "managedScope": { "rootOrgPaths": [[]], "managedAttributeKeys": [], "absencePolicy": "ignore" },
                    "organizations": [{ "path": [] }],
                    "members": []
                  }]
                }
                """);
        assertEquals("SOURCE_VALIDATION_FAILED",
                assertThrows(IdentityPluginException.class,
                        () -> DirectorySnapshotValidator.validate(rejectedOrgEmpty, Set.of("A"))).errorCode());
    }

    @Test
    void upstreamFailureValidationErrorsAndConcurrentLockProtectLocalData() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        OrganizationSvcImpl orgSvc = readField(f, "organization");
        DomainMembershipSvc memberships = readField(f, "memberships");
        SysDomainMembershipDao memberDao = readField(f, "memberDao");
        RoleSvcImpl roleSvc = readField(f, "roleSvc");

        orgSvc.saveOrgUnit(SysOrgUnit.builder().name("根").parentId(SystemUtils.ROOT_PARENT_ID).build(), "A");
        IdentityPluginConfig plugin = new IdentityPluginConfig(
                "corp-dir", true, 10,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, false), Map.of());

        // 1. Upstream 502 aborts with zero local changes.
        DirectorySyncEngine failEngine = new DirectorySyncEngine(
                registry(plugin, () -> {
                    throw new IdentityPluginException(502, "PLUGIN_CALL_FAILED", "Directory source failed");
                }),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, orgSvc, platformEvents,
                new TransactionTemplate(new PseudoTransactionManager()),
                null, null, FIXED_CLOCK);
        IdentityPluginException ex502 = assertThrows(IdentityPluginException.class,
                () -> failEngine.sync("corp-dir", "MANUAL", "superAdmin"));
        assertEquals(502, ex502.getStatusCode().value());
        assertEquals("PLUGIN_CALL_FAILED", ex502.errorCode());
        assertEquals(1, orgSvc.getSnapshot("A").units().size());

        // 2. Snapshot orgPath outside managedScope.rootOrgPaths rejected with 422 before any write.
        String outOfScopeJson = """
                {
                  "snapshotId": "snap-bad",
                  "domains": [{
                    "domainId": "A",
                    "managedScope": { "rootOrgPaths": [["受管"]], "managedAttributeKeys": [], "absencePolicy": "ignore" },
                    "organizations": [{ "path": ["越界部门"] }],
                    "members": []
                  }]
                }
                """;
        DirectorySyncEngine badEngine = new DirectorySyncEngine(
                registry(plugin, () -> snapshot(outOfScopeJson)),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, orgSvc, platformEvents,
                new TransactionTemplate(new PseudoTransactionManager()),
                null, null, FIXED_CLOCK);
        IdentityPluginException ex422 = assertThrows(IdentityPluginException.class,
                () -> badEngine.sync("corp-dir", "MANUAL", "superAdmin"));
        assertEquals(422, ex422.getStatusCode().value());
        assertEquals("SOURCE_VALIDATION_FAILED", ex422.errorCode());
        assertEquals(1, orgSvc.getSnapshot("A").units().size());

        // 3. Concurrent run on same plugin returns 409 SYNC_ALREADY_RUNNING.
        CountDownLatch entered = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        Supplier<DirectorySnapshot> blocked = () -> {
            entered.countDown();
            try {
                assertTrue(release.await(5, TimeUnit.SECONDS));
            } catch (InterruptedException e) {
                throw new AssertionError(e);
            }
            return new DirectorySnapshot("s1", null, List.of(), List.of(), List.of());
        };
        DirectorySyncEngine lockEngine = new DirectorySyncEngine(
                registry(plugin, blocked),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, orgSvc, platformEvents,
                new TransactionTemplate(new PseudoTransactionManager()),
                null, null, FIXED_CLOCK);
        ExecutorService exec = Executors.newSingleThreadExecutor();
        try {
            Future<?> first = exec.submit(() -> lockEngine.preview("corp-dir", "MANUAL", "superAdmin"));
            assertTrue(entered.await(5, TimeUnit.SECONDS));
            AtomicReference<IdentityPluginException> conflict = new AtomicReference<>();
            conflict.set(assertThrows(IdentityPluginException.class,
                    () -> lockEngine.sync("corp-dir", "MANUAL", "superAdmin")));
            assertEquals(409, conflict.get().getStatusCode().value());
            assertEquals("SYNC_ALREADY_RUNNING", conflict.get().errorCode());
            release.countDown();
            first.get(5, TimeUnit.SECONDS);
        } finally {
            exec.shutdownNow();
        }
    }

    @Test
    void disabledRevokeAndGlobalDeleteSwitchesEmitStructuredWarningCodes() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        OrganizationSvcImpl orgSvc = readField(f, "organization");
        DomainMembershipSvc memberships = readField(f, "memberships");
        SysDomainMembershipDao memberDao = readField(f, "memberDao");
        RoleSvcImpl roleSvc = readField(f, "roleSvc");

        orgSvc.saveOrgUnit(SysOrgUnit.builder().name("根").parentId(SystemUtils.ROOT_PARENT_ID).build(), "A");
        String snapshotJson = """
                {
                  "snapshotId": "snap-warn-1",
                  "domains": [{
                    "domainId": "A",
                    "managedScope": {
                      "rootOrgPaths": [[]],
                      "managedAttributeKeys": [],
                      "absencePolicy": "revoke_domain"
                    },
                    "organizations": [],
                    "members": []
                  }],
                  "globalDepartures": [
                    { "matchBy": "LOGIN_CODE", "loginCode": "departed-user" }
                  ]
                }
                """;
        IdentityPluginConfig plugin = new IdentityPluginConfig(
                "campus-cas", true, 10,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, false), Map.of());

        DirectorySyncEngine engine = new DirectorySyncEngine(
                registry(plugin, () -> snapshot(snapshotJson)),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, orgSvc, platformEvents,
                new TransactionTemplate(new PseudoTransactionManager()),
                null, null, FIXED_CLOCK);

        var preview = engine.preview("campus-cas", "MANUAL", "superAdmin");
        assertEquals("SUCCESS", preview.status());
        assertEquals(List.of(DirectorySyncEngine.WARNING_GLOBAL_DELETE_DISABLED), preview.warnings());
        assertEquals(List.of(DirectorySyncEngine.WARNING_DOMAIN_REVOKE_DISABLED), preview.domains().getFirst().warnings());
    }

    @Test
    void ambiguousManagedScopeAnchorFailsWithoutDeletingOrganizations() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        OrganizationSvcImpl orgSvc = readField(f, "organization");
        DomainMembershipSvc memberships = readField(f, "memberships");
        SysDomainMembershipDao memberDao = readField(f, "memberDao");
        RoleSvcImpl roleSvc = readField(f, "roleSvc");

        String rootId = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("集团").parentId(SystemUtils.ROOT_PARENT_ID).build(), "A");
        String dupA1 = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("研发部").parentId(rootId).build(), "A");
        String dupA2 = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("研发部").parentId(rootId).build(), "A");
        String child1 = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("一组").parentId(dupA1).build(), "A");
        String child2 = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("二组").parentId(dupA2).build(), "A");

        String emptyScopeSnapshot = """
                {
                  "snapshotId": "snap-ambiguous-anchor",
                  "domains": [{
                    "domainId": "A",
                    "managedScope": {
                      "rootOrgPaths": [["研发部"]],
                      "managedAttributeKeys": [],
                      "absencePolicy": "ignore"
                    },
                    "organizations": [],
                    "members": []
                  }]
                }
                """;
        IdentityPluginConfig plugin = new IdentityPluginConfig(
                "wecom", true, 10,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, false), Map.of());

        DirectorySyncEngine engine = new DirectorySyncEngine(
                registry(plugin, () -> snapshot(emptyScopeSnapshot)),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, orgSvc, platformEvents,
                new TransactionTemplate(new PseudoTransactionManager()),
                null, null, FIXED_CLOCK);

        var preview = engine.preview("wecom", "MANUAL", "superAdmin");
        assertEquals("FAILED", preview.domains().getFirst().status());
        assertTrue(preview.domains().getFirst().error().contains("Several organizations named [研发部]"));

        var sync = engine.sync("wecom", "MANUAL", "superAdmin");
        assertEquals("FAILED", sync.domains().getFirst().status());
        assertEquals(Set.of(rootId, dupA1, dupA2, child1, child2),
                orgSvc.getSnapshot("A").units().stream().map(SysOrgUnit::getId).collect(java.util.stream.Collectors.toSet()));
    }

    @Test
    void absentDisabledAccountIsSkippedBeforeParticipatingTransactionWrites() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        OrganizationSvcImpl orgSvc = readField(f, "organization");
        DomainMembershipSvc memberships = readField(f, "memberships");
        SysDomainMembershipDao memberDao = readField(f, "memberDao");
        RoleSvcImpl roleSvc = readField(f, "roleSvc");

        String rootId = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("集团").parentId(SystemUtils.ROOT_PARENT_ID).build(), "A");
        String engId = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("研发部").parentId(rootId).build(), "A");
        String oldId = orgSvc.saveOrgUnit(SysOrgUnit.builder().name("旧部门").parentId(rootId).build(), "A");

        SysUser disabled = makeUser("disabled-emp", "停用成员");
        f.userDao.insert(disabled);
        memberships.add("disabled-emp", "A", false);
        orgSvc.saveMembership("disabled-emp", engId, "A");
        disabled.setEnable(0);

        SysUser activeAbsent = makeUser("left-emp", "离职成员");
        f.userDao.insert(activeAbsent);
        memberships.add("left-emp", "A", false);
        orgSvc.saveMembership("left-emp", engId, "A");

        // Spy TransactionTemplate so any participating inner rollback-only would fail the outer commit just like JDBC.
        var realTx = new org.springframework.jdbc.datasource.DataSourceTransactionManager(
                ((org.springframework.jdbc.core.JdbcTemplate) readField(f.userSvc, "jdbcTemplate")).getDataSource());
        TransactionTemplate strictTx = new TransactionTemplate(realTx);
        Field userTxField = f.userSvc.getClass().getDeclaredField("transactions");
        userTxField.setAccessible(true);
        userTxField.set(f.userSvc, strictTx);

        String snapshotJson = """
                {
                  "snapshotId": "snap-disabled-absent",
                  "domains": [{
                    "domainId": "A",
                    "managedScope": {
                      "rootOrgPaths": [[]],
                      "managedAttributeKeys": [],
                      "absencePolicy": "revoke_domain"
                    },
                    "organizations": [{"path": ["研发部"]}],
                    "members": []
                  }]
                }
                """;
        IdentityPluginConfig plugin = new IdentityPluginConfig(
                "wecom", true, 10,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, true), Map.of());

        var syncOrganizations = spy(orgSvc);
        DirectorySyncEngine engine = new DirectorySyncEngine(
                registry(plugin, () -> snapshot(snapshotJson)),
                new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                f.userDao, f.userSvc, syncOrganizations, platformEvents,
                strictTx,
                null, null, FIXED_CLOCK);

        var preview = engine.preview("wecom", "MANUAL", "superAdmin");
        assertEquals("SUCCESS", preview.domains().getFirst().status());
        assertEquals(1, preview.domains().getFirst().domainMembershipsRevoked());
        assertEquals(1, preview.domains().getFirst().organizationsDeleted());
        assertTrue(preview.domains().getFirst().skipped().stream()
                .anyMatch(item -> "disabled-emp".equals(item.who())));

        verifyNoInteractions(platformEvents);
        var sync = engine.sync("wecom", "MANUAL", "superAdmin");
        assertEquals("SUCCESS", sync.domains().getFirst().status());
        var locks = inOrder(platformEvents, syncOrganizations);
        locks.verify(platformEvents).lockStream();
        locks.verify(syncOrganizations).lockDomainForDirectorySync("A");
        assertEquals(1, sync.domains().getFirst().domainMembershipsRevoked());
        assertEquals(1, sync.domains().getFirst().organizationsDeleted());
        assertNull(memberships.get("left-emp", "A"));
        assertNotNull(memberships.get("disabled-emp", "A"));
        assertFalse(orgSvc.getSnapshot("A").units().stream().anyMatch(u -> oldId.equals(u.getId())));
    }

    private static final JsonMapper SNAPSHOTS = JsonMapper.builder()
            .enable(MapperFeature.ACCEPT_CASE_INSENSITIVE_ENUMS).build();

    private static DirectorySnapshot snapshot(String json) {
        try {
            return SNAPSHOTS.readValue(json, DirectorySnapshot.class);
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
            throw new AssertionError(e);
        }
    }

    private static IdentityPluginRegistry registry(IdentityPluginConfig config, Supplier<DirectorySnapshot> source) {
        IdentityPluginRegistry registry = mock(IdentityPluginRegistry.class);
        when(registry.find(config.id())).thenReturn(Optional.of(config));
        when(registry.readDirectory(eq(config.id()), any())).thenAnswer(call -> source.get());
        return registry;
    }

    private static SysUser makeUser(String id, String userName) {
        SysUser user = new SysUser();
        user.setId(id);
        user.setLoginCode(id);
        user.setUserName(userName);
        user.setLoginPasswd("");
        user.setActive(1);
        user.setEnable(1);
        return user;
    }

    @SuppressWarnings("unchecked")
    private static <T> T readField(Object target, String name) {
        try {
            Field field = target.getClass().getDeclaredField(name);
            field.setAccessible(true);
            return (T) field.get(target);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }
}
