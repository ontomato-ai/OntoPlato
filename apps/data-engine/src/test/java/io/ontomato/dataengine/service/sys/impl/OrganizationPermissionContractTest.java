package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.OrganizationWorld.*;
import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;
import java.util.stream.Collectors;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantRecipient;
import io.ontomato.dataengine.service.sys.OrganizationSvc.PositionDraft;
import io.ontomato.dataengine.service.sys.UserSvc.AccountSummary;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareSource;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;

/**
 * Equal organization memberships, organization grants (roles and shared organization data) and the effective
 * permissions they produce, recomputed from the current facts on every call. Persistence is in memory;
 * transactions are covered by {@link OrganizationTransactionTest}.
 *
 * <p>Facts: Company > Sales > East, Ops beside Sales. Every Sales member gets the staff role (own region rows and
 * the amount column) from a subtree grant, Ops members get OPS rows; emp1 also holds a personal VIP grant.
 */
class OrganizationPermissionContractTest {

    Set<String> rows(OrganizationWorld w, String userId) {
        return w.rows(w.view(userId).effectiveDataPermission());
    }

    @Test
    void reviewDisabledContributorDoesNotBreakOtherUsersSharedRows() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, "boss"));
        SysUser contributor = w.users.records().stream().filter(user -> user.getId().equals("emp2"))
                .findFirst().orElseThrow();
        contributor.setEnable(0);
        assertEquals(Set.of("hq", "hq2", "north"), rows(w, "boss"));
        contributor.setEnable(1);
        assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, "boss"));
    }

    SysUser user(OrganizationWorld w, String id) {
        return w.users.records().stream().filter(u -> u.getId().equals(id)).findFirst().orElseThrow();
    }

    @Test
    void positionAndMemberScopesSkipDisabledContributorsAndRecoverOnEnabling() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.grantTo(holders(w.positionId("Deputy head")), Set.of(), positionScope(w.positionId("Clerk")), member("east", "emp2"));
        assertEquals(Set.of("hq2", "north", "south"), rows(w, "deputy"));
        user(w, "emp1").setEnable(0);
        // emp1's own rows and personal VIP grant are gone from the share; emp2 still counts.
        assertEquals(Set.of("hq2", "south"), rows(w, "deputy"));
        user(w, "emp2").setEnable(0);
        assertEquals(Set.of("hq2"), rows(w, "deputy"));
        assertTrue(w.view("deputy").managedOrganizationDataPermission().getRowPermissions().isEmpty());
        user(w, "emp1").setEnable(1);
        user(w, "emp2").setEnable(1);
        assertEquals(Set.of("hq2", "north", "south"), rows(w, "deputy"));
    }

    @Test
    void aRoleWithoutCurrentContributorsSharesNothingRatherThanItsWholeRule() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        // Ops has one member, whose role carries a fixed (unparameterized) OPS rule and the amount column.
        w.grantTo(holders(w.positionId("Head")), Set.of(), organizationOnly("ops"));
        assertEquals(Set.of("hq", "OPS"), rows(w, "boss"));
        user(w, "opsEmp").setEnable(0);
        var managed = w.view("boss").managedOrganizationDataPermission();
        assertTrue(managed.getRowPermissions().isEmpty());
        assertTrue(managed.getFullRowPermissions().isEmpty());
        assertEquals(Set.of("hq"), rows(w, "boss"));
        user(w, "opsEmp").setEnable(1);
        assertEquals(Set.of("hq", "OPS"), rows(w, "boss"));
    }

    @Test
    void aContributorNoLongerInTheDomainStopsContributingWithoutBreakingTheShare() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        // The domain membership is gone while the organization relation is still stored.
        w.domainMembers.records().removeIf(m -> m.getUserId().equals("emp2") && m.getDomainId().equals("A"));
        assertEquals(Set.of("hq", "hq2", "north"), rows(w, "boss"));
    }

    @Test
    void sharedRowsAreOnlyThoseOrganizationGrantsGiveThePeopleInScope() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        for (String manager : List.of("boss", "deputy")) {
            // Own rows plus each covered member's current region; emp1's personal VIP grant does not travel,
            // nor does Ops outside the scope.
            assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, manager), manager);
            // Columns and APIs stay those of the viewer's own roles.
            assertEquals(Set.of("amount"), w.columns(w.view(manager).effectiveDataPermission()), manager);
            assertFalse(w.view(manager).effectiveRoles().stream().anyMatch(role -> "vip".equals(role.getId())), manager);
        }
        EffectivePermissionView clerk = w.view("emp1");
        assertTrue(clerk.organizationShares().isEmpty());
        assertEquals(Set.of("north", "VIP"), w.rows(clerk.effectiveDataPermission()));
        assertEquals(Set.of("amount", "secret"), w.columns(clerk.effectiveDataPermission()));
        assertTrue(clerk.effectiveRoles().stream().anyMatch(role -> "vip".equals(role.getId())));
    }

    @Test
    void oneCommonShareGivesEveryDirectMemberTheSubtreeWithoutPositions() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.organization.deleteGrant(holders(w.positionId("Head")), "A");
        w.organization.deleteGrant(holders(w.positionId("Deputy head")), "A");
        assertEquals(Set.of("hq"), rows(w, "boss"));

        w.grantTo(members("sales"), Set.of(), subtree("sales"));
        for (String direct : List.of("boss", "deputy")) {
            assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, direct), direct);
        }
        assertEquals(Set.of("hq", "hq2", "north", "south", "VIP"), rows(w, "emp1"));
        // East members are not direct members of Sales and do not receive the Sales share.
        assertEquals(Set.of("south"), rows(w, "emp2"));

        // A new direct member receives it at once, and is covered by it.
        w.join("emp3", "sales");
        assertTrue(rows(w, "emp3").containsAll(Set.of("hq", "north", "south")));
        assertTrue(rows(w, "boss").contains("east"));
    }

    @Test
    void positionsSplitTheWorkByEditingTheCommonShareNotByNarrowingIt() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        String head = w.positionId("Head");
        String deputy = w.positionId("Deputy head");
        w.organization.deleteGrant(holders(head), "A");
        w.organization.deleteGrant(holders(deputy), "A");
        w.grantTo(members("sales"), Set.of(), subtree("sales"));

        // A narrow deputy grant next to the wide common one changes nothing: sources add up.
        w.grantTo(holders(deputy), Set.of(), subtree("east"));
        assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, "deputy"));

        // Moving the common grant to the head position is one edit; the wide share leaves the members.
        w.organization.saveGrant(new GrantDraft(members("sales"), holders(head), Set.of(), Set.of(subtree("sales"))), "A");
        assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, "boss"));
        assertEquals(Set.of("hq2", "south"), rows(w, "deputy"));
        assertEquals(Set.of("north", "VIP"), rows(w, "emp1"));
        assertTrue(w.scopes.records().stream().noneMatch(scope -> scope.getSourceId().equals("sales")));

        // Deleting the narrow grant does not bring anything wider back.
        w.organization.deleteGrant(holders(deputy), "A");
        assertEquals(Set.of("hq2"), rows(w, "deputy"));
    }

    @Test
    void anyOrganizationOfTheDomainCanBeSharedButNothingFromAnotherDomain() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        GrantDraft before = new GrantDraft(holders(w.positionId("Head")), holders(w.positionId("Head")), Set.of(),
                Set.of(subtree("sales"), organizationOnly("ops")));
        w.organization.saveGrant(before, "A");
        // The head is not an Ops member and needs no membership there to see Ops rows.
        assertTrue(rows(w, "boss").contains("OPS"));

        Set<SysOrgGrantScope> stored = Set.copyOf(w.scopes.records());
        List<Supplier<GrantDraft>> foreign = List.of(
                () -> new GrantDraft(before.original(), before.recipient(), Set.of(), Set.of(subtree("bSales"))),
                () -> new GrantDraft(before.original(), before.recipient(), Set.of("bStaff"), Set.of()),
                () -> new GrantDraft(before.original(), before.recipient(), Set.of(), Set.of(member("sales", "bUser"))),
                () -> new GrantDraft(null, members("bSales"), Set.of(), Set.of(subtree("sales"))),
                () -> new GrantDraft(before.original(), before.recipient(), Set.of(), Set.of(positionScope("unknown"))));
        for (Supplier<GrantDraft> draft : foreign) {
            assertThrows(OwnerRefusal.class, () -> w.organization.saveGrant(draft.get(), "A"));
            assertEquals(stored, Set.copyOf(w.scopes.records()));
        }
    }

    @Test
    void scopesCombineOrganizationsPositionsAndMembersEachInItsOwnOrganization() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        String deputy = w.positionId("Deputy head");
        String clerk = w.positionId("Clerk");
        // emp1 also belongs to Ops: that membership is not part of a scope naming emp1 in Sales.
        w.join("emp1", "ops");
        w.grantTo(holders(deputy), Set.of(), positionScope(clerk), member("east", "emp2"), member("sales", "emp1"));
        assertEquals(Set.of("hq2", "north", "south"), rows(w, "deputy"));
        assertEquals(Set.of("north", "OPS", "VIP"), rows(w, "emp1"));

        // Leaving East ends that member scope; the scope item stays and counts again after rejoining.
        w.organization.removeMembership("emp2", "east", "A");
        assertEquals(Set.of("hq2", "north"), rows(w, "deputy"));
        w.join("emp2", "east");
        assertEquals(Set.of("hq2", "north", "south"), rows(w, "deputy"));

        // The overlapping position and member scopes are independent: without the holder emp1 still counts.
        w.organization.savePosition(new PositionDraft(clerk, "sales", "Clerk", "", Set.of()), "A");
        assertEquals(Set.of("hq2", "north", "south"), rows(w, "deputy"));
        w.grantTo(holders(deputy), Set.of(), positionScope(clerk), member("east", "emp2"));
        assertEquals(Set.of("hq2", "south"), rows(w, "deputy"));
        w.organization.savePosition(new PositionDraft(clerk, "sales", "Clerk", "", Set.of("emp1")), "A");
        assertEquals(Set.of("hq2", "north", "south"), rows(w, "deputy"));
    }

    @Test
    void anOrganizationOnlyScopeLeavesItsDescendantsOutEvenBesideItsSubtree() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        GrantRecipient head = holders(w.positionId("Head"));
        w.grantTo(head, Set.of(), organizationOnly("sales"));
        assertEquals(Set.of("hq", "hq2", "north"), rows(w, "boss"));
        w.grantTo(head, Set.of(), organizationOnly("sales"), subtree("east"));
        assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, "boss"));
        w.grantTo(head, Set.of(), subtree("sales"), organizationOnly("sales"));
        assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, "boss"));
        w.grantTo(holders(w.positionId("Deputy head")), Set.of(), organizationOnly("east"));
        assertEquals(Set.of("hq2", "south"), rows(w, "deputy"));
    }

    @Test
    void sharesFollowMembershipTreeAttributeAndRoleChanges() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.join("emp3", "east");
        assertTrue(rows(w, "boss").contains("east"));

        w.attr("emp2", "south-2");
        assertTrue(w.view("boss").effectiveDataPermission().getRowPermissions().stream()
                .anyMatch(row -> row.getCustomMqlFragment().contains("south-2")));

        w.organization.removeMembership("emp3", "east", "A");
        assertFalse(rows(w, "boss").contains("east"));

        // Ops moved under Sales enters the Sales subtree with its own grants.
        SysOrgUnit ops = w.units.records().stream().filter(unit -> unit.getId().equals("ops")).findFirst().orElseThrow();
        w.organization.saveOrgUnit(SysOrgUnit.builder().id("ops").parentId("sales").name(ops.getName()).build(), "A");
        assertTrue(rows(w, "boss").contains("OPS"));

        // Taking the role grant away removes every row it contributed, for members and viewers alike.
        w.grants.records().removeIf(grant -> grant.getRoleId().equals("staff"));
        assertEquals(Set.of("OPS"), rows(w, "boss"));
        assertEquals(Set.of("VIP"), rows(w, "emp1"));
    }

    @Test
    void rolesOfAGrantGiveFunctionsAndRowsToTheRecipientOnly() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        String head = w.positionId("Head");
        w.grantTo(holders(head), Set.of("vip"), subtree("sales"));
        EffectivePermissionView boss = w.view("boss");
        assertTrue(boss.effectiveRoles().stream().anyMatch(role -> "vip".equals(role.getId())));
        assertEquals(Set.of("amount", "secret"), w.columns(boss.effectiveDataPermission()));
        assertTrue(w.rows(boss.effectiveDataPermission()).contains("VIP"));
        // The holder's role is not applied to the people of the shared scope.
        assertFalse(w.view("deputy").effectiveRoles().stream().anyMatch(role -> "vip".equals(role.getId())));
        assertEquals(Set.of("hq", "hq2", "north", "south", "VIP"), rows(w, "boss"));

        // Roles alone, without shared data, are a valid grant; nothing at all is not.
        w.grantTo(holders(head), Set.of("vip"));
        assertEquals(Set.of("hq", "VIP"), rows(w, "boss"));
        assertThrows(OwnerRefusal.class, () -> w.organization.saveGrant(
                new GrantDraft(holders(head), holders(head), Set.of(), Set.of()), "A"));
    }

    @Test
    void grantSavesAreWholeAndStaleOrMissingEditsAreRejected() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        String head = w.positionId("Head");
        Set<SysOrgGrantScope> stored = Set.copyOf(w.scopes.records());
        // A new grant for a recipient that already has one, an edit of a grant that does not exist, and
        // missing relations change nothing.
        for (GrantDraft draft : List.of(
                new GrantDraft(null, holders(head), Set.of(), Set.of(subtree("east"))),
                new GrantDraft(members("east"), holders(head), Set.of(), Set.of(subtree("east"))),
                new GrantDraft(holders(head), holders(w.positionId("Deputy head")), Set.of(), Set.of(subtree("east"))))) {
            assertThrows(OwnerRefusal.class, () -> w.organization.saveGrant(draft, "A"), draft.toString());
            assertEquals(stored, Set.copyOf(w.scopes.records()), draft.toString());
        }
        for (GrantDraft draft : List.of(
                new GrantDraft(holders(head), holders(head), null, Set.of(subtree("east"))),
                new GrantDraft(holders(head), holders(head), Set.of(), null))) {
            assertThrows(ServiceException.class, () -> w.organization.saveGrant(draft, "A"), draft.toString());
            assertEquals(stored, Set.copyOf(w.scopes.records()), draft.toString());
        }
        assertThrows(OwnerRefusal.class, () -> w.organization.deleteGrant(members("east"), "A"));
    }

    @Test
    void deletingAnOrganizationCleansExternalScopesWhileDeletingAPositionStillBlocksWhileReferenced() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        String clerk = w.positionId("Clerk");
        w.unit("empty", "company", "A");
        String emptyLead = w.position("empty", "EmptyLead", Set.of());
        w.grantTo(members("sales"), Set.of(), organizationOnly("empty"), positionScope(emptyLead), positionScope(clerk));
        w.organization.savePosition(new PositionDraft(clerk, "sales", "Clerk", "", Set.of()), "A");
        // Independent position deletion still refuses while referenced by another grant.
        assertThrows(OwnerRefusal.class, () -> w.organization.deletePosition(clerk, "A"));

        // Deleting an organization cascades its positions and clears external scopes referencing them without leaving dangling scopes.
        w.organization.deleteOrgUnit("empty", "A");
        assertTrue(w.scopes.records().stream().noneMatch(s -> "empty".equals(s.getTargetId()) || emptyLead.equals(s.getTargetId())));
        // Authorization evaluation on sales remains valid with only the surviving clerk position scope.
        assertDoesNotThrow(() -> w.organization.getUserAuthorization("emp1", "A").shares());

        w.organization.deleteGrant(members("sales"), "A");
        w.organization.deletePosition(clerk, "A");

        // A member scope may only name a current member of that organization.
        assertThrows(OwnerRefusal.class, () -> w.grantTo(members("sales"), Set.of(), member("sales", "emp2")));
    }

    @Test
    void deletingAPositionDeletesItsOwnGrantButNotWhileHeldOrSharedByAnotherGrant() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        String head = w.positionId("Head");
        String deputy = w.positionId("Deputy head");
        // Head's own grant: a role and shared data, including Head itself.
        w.grantTo(holders(head), Set.of("vip"), subtree("sales"), positionScope(head));
        Set<SysOrgRoleGrant> roles = Set.copyOf(w.grants.records());
        Set<SysOrgGrantScope> scopes = Set.copyOf(w.scopes.records());

        // Still held by boss.
        assertThrows(OwnerRefusal.class, () -> w.organization.deletePosition(head, "A"));
        w.organization.savePosition(new PositionDraft(head, "sales", "Head", "", Set.of()), "A");
        // Still named by the deputy's grant.
        w.grantTo(holders(deputy), Set.of(), subtree("sales"), positionScope(head));
        Set<SysOrgGrantScope> shared = Set.copyOf(w.scopes.records());
        assertThrows(OwnerRefusal.class, () -> w.organization.deletePosition(head, "A"));
        assertEquals(roles, Set.copyOf(w.grants.records()));
        assertEquals(shared, Set.copyOf(w.scopes.records()));

        w.grantTo(holders(deputy), Set.of(), subtree("sales"));
        w.organization.deletePosition(head, "A");
        assertTrue(w.positions.records().stream().noneMatch(position -> position.getId().equals(head)));
        assertTrue(w.grants.records().stream().noneMatch(grant -> grant.getSourceId().equals(head)));
        assertTrue(w.scopes.records().stream().noneMatch(scope -> scope.getSourceId().equals(head)));
        assertTrue(scopes.stream().anyMatch(scope -> scope.getSourceId().equals(head)));
        assertEquals(Set.of("hq", "hq2", "north", "south"), rows(w, "deputy"));
    }

    @Test
    void membershipsAreEqualAndLeavingOneKeepsTheOthers() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.join("boss", "ops");
        assertThrows(OwnerRefusal.class, () -> w.join("bUser", "sales"));
        String opsLead = w.position("ops", "Ops lead", Set.of("boss"));
        // Joining again keeps the one membership and the positions held there.
        w.join("boss", "ops");
        assertEquals(1, w.memberships.records().stream()
                .filter(m -> m.getUserId().equals("boss") && m.getOrgId().equals("ops")).count());
        assertTrue(w.assignments.records().stream().anyMatch(a -> a.getPositionId().equals(opsLead)));
        assertEquals(Set.of("hq", "hq2", "north", "south", "OPS"), rows(w, "boss"));

        w.organization.removeMembership("boss", "sales", "A");
        EffectivePermissionView boss = w.view("boss");
        assertTrue(boss.organizationShares().isEmpty());
        assertEquals(Set.of("OPS"), w.rows(boss.effectiveDataPermission()));
        assertEquals(List.of("ops"), w.memberships.records().stream().filter(m -> m.getUserId().equals("boss"))
                .map(SysOrgMembership::getOrgId).toList());
        assertEquals(Set.of(opsLead), w.assignments.records().stream().filter(a -> a.getUserId().equals("boss"))
                .map(SysOrgPositionAssignment::getPositionId).collect(Collectors.toSet()));
        // The Head position, its grant and the other holders are untouched; boss no longer counts in Sales.
        assertTrue(w.positions.records().stream().anyMatch(p -> p.getName().equals("Head")));
        assertEquals(Set.of("hq2", "north", "south"), rows(w, "deputy"));

        // Leaving the last organization is allowed.
        w.organization.removeMembership("boss", "ops", "A");
        assertTrue(w.memberships.records().stream().noneMatch(m -> m.getUserId().equals("boss")));
        assertTrue(w.assignments.records().stream().noneMatch(a -> a.getUserId().equals("boss")));
        assertThrows(OwnerRefusal.class, () -> w.organization.removeMembership("boss", "ops", "A"));
    }

    @Test
    void assigneesMustAlreadyBelongToThePositionsOrganization() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        assertThrows(OwnerRefusal.class, () -> w.position("sales", "Analyst", Set.of("opsEmp")));
        assertThrows(OwnerRefusal.class, () -> w.position("sales", "Analyst", Set.of("bUser")));
        // emp2 belongs to the descendant East only, which is not membership of Sales itself.
        assertThrows(OwnerRefusal.class, () -> w.position("sales", "Analyst", Set.of("emp2")));
        assertTrue(w.positions.records().stream().noneMatch(p -> p.getName().equals("Analyst")));

        w.join("opsEmp", "sales");
        String analyst = w.position("sales", "Analyst", Set.of("opsEmp"));
        w.grantTo(holders(analyst), Set.of("vip"));
        assertTrue(w.view("opsEmp").effectiveRoles().stream().anyMatch(role -> "vip".equals(role.getId())));

        // Every save checks every holder, the ones already assigned included.
        assertThrows(OwnerRefusal.class, () -> w.organization.savePosition(
                new PositionDraft(analyst, "sales", "Analyst", "", Set.of("opsEmp", "emp2")), "A"));
        w.organization.savePosition(new PositionDraft(analyst, "sales", "Analyst", "", Set.of()), "A");
        assertTrue(w.assignments.records().stream().noneMatch(a -> a.getPositionId().equals(analyst)));
        assertFalse(w.view("opsEmp").effectiveRoles().stream().anyMatch(role -> "vip".equals(role.getId())));
    }

    @Test
    void theViewNamesEverySourceAndScopeOfTheShares() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        String head = w.positionId("Head");
        String clerk = w.positionId("Clerk");
        w.grantTo(holders(head), Set.of("vip"), subtree("sales"), positionScope(clerk), member("east", "emp2"));
        EffectivePermissionView boss = w.view("boss");
        assertEquals(Set.of(
                new OrganizationShareView("position", head, "sales", "subtree", "sales", null),
                new OrganizationShareView("position", head, "sales", "position", clerk, null),
                new OrganizationShareView("position", head, "sales", "member", "east", "emp2")),
                boss.organizationShares().stream().map(OrganizationShareSource::share).collect(Collectors.toSet()));
        assertEquals(Map.of("sales", List.of("company", "sales"), "east", List.of("company", "sales", "east")),
                boss.organizationPaths());
        assertEquals(Map.of(head, List.of("company", "sales", "Head"), clerk, List.of("company", "sales", "Clerk")),
                boss.positionPaths());
        assertEquals(Map.of("emp2", new AccountSummary("emp2", "emp2", "emp2")), boss.memberAccounts());
    }
}
