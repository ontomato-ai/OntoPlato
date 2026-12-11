package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.service.sys.OrganizationSvc.PositionDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.UserMemberships;

/**
 * Organization memberships: each exists or not and may be locked; positions are maintained by hand only. Sales has the
 * positions Head and Clerk, its child East (the region) has East head; Ops is beside Sales. Domain B has bSales.
 */
class OrganizationMembershipTest {

    OrganizationWorld w;
    String head;
    String clerk;
    String eastHead;

    @BeforeEach
    void setUp() throws Exception {
        w = new OrganizationWorld();
        head = w.position("sales", "Head", Set.of());
        clerk = w.position("sales", "Clerk", Set.of());
        eastHead = w.position("east", "East head", Set.of());
    }

    int replace(String userId, String... orgIds) {
        return w.organization.replaceMemberships(List.of(new UserMemberships(userId, List.of(orgIds))), "A");
    }

    void lock(String userId, String orgId, boolean locked) {
        w.organization.setMembershipLocked(userId, orgId, locked, "A");
    }

    void holders(String positionId, String orgId, String name, String... userIds) {
        w.organization.savePosition(new PositionDraft(positionId, orgId, name, "", Set.of(userIds)), "A");
    }

    /** The user's memberships as organization -> "locked" or "unlocked"; one entry per membership row. */
    Map<String, String> memberships(String userId) {
        Map<String, String> result = new TreeMap<>();
        for (SysOrgMembership row : w.memberships.records()) {
            if (!row.getUserId().equals(userId)) continue;
            assertNull(result.put(row.getOrgId(), row.getLocked() == 1 ? "locked" : "unlocked"), "one row per membership");
        }
        return result;
    }

    /** Names of the positions the user holds. */
    Set<String> positions(String userId) {
        Set<String> names = new TreeSet<>();
        for (SysOrgPositionAssignment row : w.assignments.records()) {
            if (!row.getUserId().equals(userId)) continue;
            names.add(w.positions.records().stream().filter(p -> p.getId().equals(row.getPositionId()))
                    .findFirst().orElseThrow().getName());
        }
        return names;
    }

    List<String> facts() {
        List<String> facts = new ArrayList<>();
        w.memberships.records().forEach(m -> facts.add(m.getUserId() + "@" + m.getOrgId() + ":" + m.getLocked()));
        w.assignments.records().forEach(a -> facts.add(a.getUserId() + "@" + a.getPositionId()));
        w.units.records().forEach(u -> facts.add("unit " + u.getId()));
        facts.sort(null);
        return facts;
    }

    @Test
    void joiningIsUnlockedAndJoiningAgainKeepsTheLockAndPositions() {
        w.join("emp1", "sales");
        assertEquals(Map.of("sales", "unlocked"), memberships("emp1"));
        holders(clerk, "sales", "Clerk", "emp1");
        lock("emp1", "sales", true);
        w.join("emp1", "sales");
        assertEquals(Map.of("sales", "locked"), memberships("emp1"));
        assertEquals(Set.of("Clerk"), positions("emp1"));
    }

    @Test
    void aLockedMembershipIsRemovedOnlyAfterUnlockingAndThenEndsItsPositions() {
        w.join("emp1", "sales");
        w.join("emp1", "ops");
        holders(clerk, "sales", "Clerk", "emp1");
        holders(head, "sales", "Head", "emp1");
        lock("emp1", "sales", true);

        assertThrows(OwnerRefusal.class, () -> w.organization.removeMembership("emp1", "sales", "A"));
        assertEquals(Map.of("sales", "locked", "ops", "unlocked"), memberships("emp1"));
        assertEquals(Set.of("Clerk", "Head"), positions("emp1"));

        lock("emp1", "sales", false);
        w.organization.removeMembership("emp1", "sales", "A");
        assertEquals(Map.of("ops", "unlocked"), memberships("emp1"));
        assertEquals(Set.of(), positions("emp1"));
        assertThrows(OwnerRefusal.class, () -> w.organization.removeMembership("emp1", "sales", "A"));
    }

    @Test
    void onlyAnExistingMembershipOfTheDomainCanBeLocked() {
        assertThrows(OwnerRefusal.class, () -> lock("emp1", "sales", true));
        assertThrows(ServiceException.class, () -> lock("emp1", null, true));
        assertThrows(OwnerRefusal.class, () -> lock("bUser", "sales", true));
        w.join("emp1", "sales");
        assertThrows(OwnerRefusal.class, () -> w.organization.setMembershipLocked("emp1", "sales", true, "B"));
        assertEquals(Map.of("sales", "unlocked"), memberships("emp1"));
    }

    @Test
    void replacingKeepsTheLocksAndPositionsOfKeptMembershipsAndEndsTheRest() {
        w.join("boss", "sales");
        w.join("boss", "east");
        holders(head, "sales", "Head", "boss");
        holders(eastHead, "east", "East head", "boss");
        lock("boss", "sales", true);

        assertEquals(1, replace("boss", "sales", "ops"));

        assertEquals(Map.of("sales", "locked", "ops", "unlocked"), memberships("boss"));
        assertEquals(Set.of("Head"), positions("boss"), "the East assignment ended with the membership");
        w.grantTo(OrganizationWorld.members("east"), Set.of("vip"));
        assertFalse(w.organization.getUserAuthorization("boss", "A").roleIds().contains("vip"));

        assertEquals(0, replace("boss", "ops", "sales"), "the same organizations change nothing");
    }

    @Test
    void leavingOutALockedMembershipRefusesTheWholeRequest() {
        w.join("emp1", "sales");
        lock("emp1", "sales", true);
        w.join("emp2", "east");
        List<String> before = facts();
        // A valid first user does not survive the refusal of the second.
        assertThrows(OwnerRefusal.class, () -> w.organization.replaceMemberships(List.of(
                new UserMemberships("emp2", List.of("ops")), new UserMemberships("emp1", List.of("east"))), "A"));
        assertThrows(OwnerRefusal.class, () -> replace("emp1"));
        assertEquals(before, facts());
    }

    @Test
    void usersMissingFromTheRequestAreLeftAloneAndChangedUsersAreCounted() {
        w.join("emp3", "ops");
        assertEquals(2, w.organization.replaceMemberships(List.of(new UserMemberships("emp1", List.of("sales")),
                new UserMemberships("emp2", List.of("east")), new UserMemberships("opsEmp", List.of())), "A"));
        assertEquals(Map.of("sales", "unlocked"), memberships("emp1"));
        assertEquals(Map.of("east", "unlocked"), memberships("emp2"));
        assertEquals(Map.of(), memberships("opsEmp"));
        assertEquals(Map.of("ops", "unlocked"), memberships("emp3"));
        assertEquals(1, replace("emp1", "ops"));
        assertEquals(Map.of("ops", "unlocked"), memberships("emp1"));
        assertEquals(Map.of("east", "unlocked"), memberships("emp2"));
    }

    @Test
    void anInvalidRequestChangesNothing() {
        w.join("emp1", "sales");
        w.join("emp2", "east");
        holders(eastHead, "east", "East head", "emp2");
        List<String> before = facts();
        List<List<UserMemberships>> invalidShape = List.of(
                List.of(),
                Arrays.asList((UserMemberships) null),
                List.of(new UserMemberships(" ", List.of("sales"))),
                List.of(new UserMemberships("emp1", null)),
                List.of(new UserMemberships("emp1", Arrays.asList("sales", " "))),
                List.of(new UserMemberships("emp1", List.of("sales")), new UserMemberships("emp1", List.of())));
        for (List<UserMemberships> batch : invalidShape) {
            assertThrows(ServiceException.class, () -> w.organization.replaceMemberships(batch, "A"), batch::toString);
            assertEquals(before, facts(), batch::toString);
        }
        List<List<UserMemberships>> refusedTargets = List.of(
                // Another domain's user and organization; an unknown user and organization.
                List.of(new UserMemberships("bUser", List.of("sales"))),
                List.of(new UserMemberships("emp1", List.of("bSales"))),
                List.of(new UserMemberships("ghost", List.of("sales"))),
                List.of(new UserMemberships("emp1", List.of("nowhere"))),
                // A valid first item does not survive an invalid second one.
                List.of(new UserMemberships("emp2", List.of()), new UserMemberships("emp1", List.of("bSales"))));
        for (List<UserMemberships> batch : refusedTargets) {
            assertThrows(OwnerRefusal.class, () -> w.organization.replaceMemberships(batch, "A"), batch::toString);
            assertEquals(before, facts(), batch::toString);
        }
        assertThrows(ServiceException.class, () -> w.organization.replaceMemberships(null, "A"));
        assertEquals(before, facts());
    }

    @Test
    void positionsTakeTheCompleteAssigneeListOfMembersOnly() {
        replace("emp1", "sales");
        assertThrows(ServiceException.class, () -> w.organization.savePosition(
                new PositionDraft(clerk, "sales", "Clerk", "", null), "A"));
        assertThrows(OwnerRefusal.class, () -> holders(clerk, "sales", "Clerk", "emp2"));
        holders(clerk, "sales", "Clerk", "emp1");
        assertEquals(Set.of("Clerk"), positions("emp1"));
        holders(clerk, "sales", "Clerk");
        assertEquals(Set.of(), positions("emp1"));
        assertEquals(Map.of("sales", "unlocked"), memberships("emp1"));
    }

    @Test
    void deletingAnOrganizationCascadesSubtreeMembershipsPositionsGrantsAndExternalScopes() {
        w.unit("team", "sales", "A");
        w.unit("subteam", "team", "A");
        w.join("emp1", "team");
        w.join("emp1", "subteam");
        w.join("emp2", "team");
        w.join("emp2", "ops");
        lock("emp1", "team", true);
        String teamLead = w.position("team", "Lead", Set.of("emp1"));
        String subLead = w.position("subteam", "SubLead", Set.of("emp1"));
        // Grants owned by the deleted org and deleted position (multi-role + self scope count as one logical grant each).
        w.grantTo(OrganizationWorld.members("team"), Set.of("vip", "staff"), OrganizationWorld.organizationOnly("team"));
        w.grantTo(OrganizationWorld.holders(teamLead), Set.of("vip"), OrganizationWorld.positionScope(teamLead));
        // External grants on ops pointing to the deleted org, its descendant, and its position.
        w.grantTo(OrganizationWorld.members("ops"), Set.of("opsRole"),
                OrganizationWorld.organizationOnly("team"),
                OrganizationWorld.subtree("subteam"),
                OrganizationWorld.positionScope(subLead),
                OrganizationWorld.organizationOnly("ops"));

        var impact = w.organization.inspectDeleteOrgUnit("team", "A");
        assertEquals("team", impact.unitName());
        assertEquals(1, impact.descendantCount());
        assertEquals(2, impact.memberCount());
        assertEquals(2, impact.positionCount());
        assertEquals(2, impact.grantCount());
        assertEquals(3, impact.sharedScopeCount());

        w.organization.deleteOrgUnit("team", "A");

        assertEquals(Map.of(), memberships("emp1"), "locked and unlocked memberships in deleted subtree are removed");
        assertEquals(Map.of("ops", "unlocked"), memberships("emp2"), "memberships outside deleted subtree stay intact");
        assertEquals(Set.of(), positions("emp1"));
        assertTrue(w.units.records().stream().noneMatch(u -> u.getId().equals("team") || u.getId().equals("subteam")));
        assertTrue(w.positions.records().stream().noneMatch(p -> p.getId().equals(teamLead) || p.getId().equals(subLead)));
        assertTrue(w.assignments.records().stream().noneMatch(a -> a.getPositionId().equals(teamLead) || a.getPositionId().equals(subLead)));
        assertTrue(w.grants.records().stream().noneMatch(g ->
                Set.of("team", "subteam", teamLead, subLead).contains(g.getSourceId())));
        assertTrue(w.scopes.records().stream().noneMatch(s ->
                Set.of("team", "subteam", teamLead, subLead).contains(s.getSourceId())
                        || Set.of("team", "subteam", teamLead, subLead).contains(s.getTargetId())));
        // ops keeps its own role grant and its surviving scope targeting ops.
        assertTrue(w.grants.records().stream().anyMatch(g -> "ops".equals(g.getSourceId()) && "opsRole".equals(g.getRoleId())));
        assertTrue(w.scopes.records().stream().anyMatch(s -> "ops".equals(s.getSourceId()) && "ops".equals(s.getTargetId())));
    }

    @Test
    void clearingAUsersRelationsOrTheDomainEndsLockedMembershipsToo() {
        w.join("emp1", "sales");
        w.join("emp1", "east");
        lock("emp1", "sales", true);
        holders(clerk, "sales", "Clerk", "emp1");
        w.join("emp2", "east");
        w.organization.deleteUserRelations(Set.of("emp1"), "A");
        assertEquals(Map.of(), memberships("emp1"));
        assertEquals(Set.of(), positions("emp1"));
        assertEquals(Map.of("east", "unlocked"), memberships("emp2"));
    }

    @Test
    void leavingTheDomainOrDeletingTheDomainOrTheGlobalAccountEndsLockedMemberships() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        for (String[] relation : List.of(new String[] { "A", "alice" }, new String[] { "B", "alice" },
                new String[] { "B", "only-b" })) {
            String id = relation[0] + relation[1];
            f.orgMembers.records().add(SysOrgMembership.builder().id("m" + id).userId(relation[1]).domainId(relation[0])
                    .orgId("org").locked(1).build());
            f.assignments.records().add(SysOrgPositionAssignment.builder().id("a" + id).userId(relation[1])
                    .domainId(relation[0]).positionId("p").build());
        }
        f.userSvc.deleteByIds(Set.of("only-b"), "B");
        assertEquals(List.of("mAalice", "mBalice"), f.orgMembers.records().stream().map(SysOrgMembership::getId).toList());
        assertEquals(List.of("aAalice", "aBalice"), f.assignments.records().stream().map(SysOrgPositionAssignment::getId).toList());

        f.login("superAdmin", null);
        f.domainSvc.delete("A");
        assertEquals(List.of("mBalice"), f.orgMembers.records().stream().map(SysOrgMembership::getId).toList());
        assertEquals(List.of("aBalice"), f.assignments.records().stream().map(SysOrgPositionAssignment::getId).toList());

        f.userSvc.deleteGlobalByIds(Set.of("alice"));
        assertEquals(List.of(), f.orgMembers.records());
        assertEquals(List.of(), f.assignments.records());
    }
}
