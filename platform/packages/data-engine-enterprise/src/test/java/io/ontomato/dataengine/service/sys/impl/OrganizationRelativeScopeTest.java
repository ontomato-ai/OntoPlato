package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.OrganizationWorld.*;
import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.stream.Collectors;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;


import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantRecipient;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantScope;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareSource;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareSource.RoleContribution;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;
import io.ontomato.dataengine.service.sys.bean.permission.RowPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * Relative shared data scopes, taken at each recipient's own organizations, and the preset grant that lets the
 * members of every organization see the organization-granted rows of its descendants.
 *
 * <p>Facts: Company > Sales > East > East-1, Sales > North, Company > R&D > Lab. Every member of the tree gets the
 * staff role (rows of the member's own region, r-&lt;user&gt;) from its organization. boss and deputy are
 * direct Sales members, emp1 is in East, emp2 in East-1, emp3 in North, rdHead in R&D and labEmp in Lab. The only
 * sharing is the preset grant: the members of Company and its descendants see the descendants of their own
 * organizations.
 */
class OrganizationRelativeScopeTest {

    OrganizationWorld w;

    static GrantScope relative(String scopeType) {
        return new GrantScope(scopeType, null, null);
    }

    static GrantRecipient tree(String orgId) {
        return new GrantRecipient("subtree", orgId);
    }

    void account(String userId) {
        w.users.records().add(DomainIdentityContractTest.account(userId));
        w.domainMembers.records().add(SysDomainMembership.builder().id("dm-" + userId).domainId("A").userId(userId)
                .isAdmin(0).build());
    }

    @BeforeEach
    void world() throws Exception {
        w = new OrganizationWorld();
        w.unit("east1", "east", "A"); w.unit("north", "sales", "A"); w.unit("rd", "company", "A"); w.unit("lab", "rd", "A");
        w.grants.records().removeIf(grant -> grant.getDomainId().equals("A"));
        w.directRoles.records().clear();
        // Staff is granted organization by organization: the root's subtree recipient holds the preset grant.
        for (String orgId : List.of("company", "sales", "east", "east1", "north", "rd", "lab")) {
            w.grant("organization", orgId, "staff", "A");
        }
        account("rdHead"); account("labEmp");
        Map<String, String> members = Map.of("boss", "sales", "deputy", "sales", "emp1", "east", "emp2", "east1",
                "emp3", "north", "rdHead", "rd", "labEmp", "lab");
        members.forEach((userId, orgId) -> {
            w.join(userId, orgId);
            w.attr(userId, "r-" + userId);
        });
        w.grantTo(tree("company"), Set.of(), relative(SysOrgGrantScope.SELF_DESCENDANTS));
    }

    Set<String> rows(String userId) {
        return values(w.view(userId).effectiveDataPermission());
    }

    static Set<String> values(UserDataPermission permission) {
        return PermissionQueryFixture.rows(permission, "region", List.of("r-boss", "r-deputy", "r-emp1", "r-emp2",
                "r-emp3", "r-rdHead", "r-labEmp", "VIP", "OPS", "B-ONLY", "ungranted"));
    }

    static Set<String> regions(String... userIds) {
        return Set.of(userIds).stream().map(id -> "r-" + id).collect(Collectors.toCollection(TreeSet::new));
    }

    @Test
    void scenario1EachOrganizationSeesItsDescendantsButNotItselfOrItsSiblings() {
        assertEquals(regions("boss", "emp1", "emp2", "emp3"), rows("boss"));
        assertEquals(regions("deputy", "emp1", "emp2", "emp3"), rows("deputy"), "colleagues do not see each other");
        assertEquals(regions("emp1", "emp2"), rows("emp1"), "East sees East-1, not North");
        assertEquals(regions("emp2"), rows("emp2"), "a leaf organization sees nothing more");
        assertEquals(regions("rdHead", "labEmp"), rows("rdHead"));
    }

    @Test
    void scenario2APersonInTwoOrganizationsGetsTheDescendantsOfBoth() {
        w.join("deputy", "rd");
        assertEquals(regions("deputy", "emp1", "emp2", "emp3", "labEmp"), rows("deputy"));
        List<OrganizationShareView> shares = w.view("deputy").organizationShares().stream()
                .map(OrganizationShareSource::share).toList();
        assertEquals(Set.of("sales", "rd"), shares.stream().map(OrganizationShareView::targetId).collect(Collectors.toSet()),
                "one share per base organization");
    }

    @Test
    void scenario3MovingAnOrganizationMovesWhoSeesIt() {
        w.organization.saveOrgUnit(SysOrgUnit.builder().id("east").parentId("rd").name("east").build(), "A");
        assertEquals(regions("boss", "emp3"), rows("boss"));
        assertEquals(regions("rdHead", "labEmp", "emp1", "emp2"), rows("rdHead"));
    }

    @Test
    void scenario4DeletingThePresetRemovesItsSharesAndNothingRecreatesIt() {
        w.organization.deleteGrant(tree("company"), "A");
        assertEquals(regions("boss"), rows("boss"));
        assertEquals(regions("emp1"), rows("emp1"));
        assertTrue(w.scopes.records().isEmpty());
        // Ordinary writes, including saving the root, do not bring it back.
        w.organization.saveOrgUnit(SysOrgUnit.builder().id("company").parentId("0").name("Company").build(), "A");
        w.organization.saveOrgUnit(SysOrgUnit.builder().parentId("sales").name("West").build(), "A");
        assertTrue(w.scopes.records().isEmpty());
    }

    @Test
    void scenario5ADeputyLimitedToEastByNarrowingThePresetAndAddingAPositionScope() {
        String head = w.position("sales", "Head", Set.of("boss"));
        String deputy = w.position("sales", "Deputy head", Set.of("deputy"));
        Map<String, Set<String>> before = Map.of("boss", rows("boss"), "emp1", rows("emp1"), "emp2", rows("emp2"),
                "emp3", rows("emp3"), "rdHead", rows("rdHead"));

        // The preset moves from the whole tree to its branches below Sales, and the head position keeps the Sales
        // view; the deputy position is given East only.
        GrantScope below = relative(SysOrgGrantScope.SELF_DESCENDANTS);
        w.organization.saveGrant(new GrantDraft(tree("company"), tree("east"), Set.of(), Set.of(below)), "A");
        w.grantTo(tree("rd"), Set.of(), below);
        w.grantTo(holders(head), Set.of(), below);
        w.grantTo(holders(deputy), Set.of(), subtree("east"));

        assertEquals(regions("deputy", "emp1", "emp2"), rows("deputy"));
        before.forEach((userId, rows) -> assertEquals(rows, rows(userId), userId));
    }

    @Test
    void scenario6APositionRecipientIsTakenAtThePositionsOrganizationOnly() {
        w.organization.deleteGrant(tree("company"), "A");
        w.join("emp1", "rd");
        String eastLead = w.position("east", "East lead", Set.of("emp1"));
        w.grantTo(holders(eastLead), Set.of(), relative(SysOrgGrantScope.SELF_SUBTREE));
        assertEquals(regions("emp1", "emp2"), rows("emp1"), "East and below, nothing of R&D");
        assertEquals(List.of(new OrganizationShareView("position", eastLead, "east", SysOrgGrantScope.SELF_SUBTREE,
                "east", null)), w.view("emp1").organizationShares().stream().map(OrganizationShareSource::share).toList());

        w.grantTo(holders(eastLead), Set.of(), relative(SysOrgGrantScope.SELF_ORGANIZATION));
        w.join("emp3", "east");
        assertEquals(regions("emp1", "emp3"), rows("emp1"), "East's own members only");
    }

    @Test
    void relativeAndAbsoluteScopesCombineAsAUnion() {
        w.grantTo(members("east"), Set.of("staff"), relative(SysOrgGrantScope.SELF_SUBTREE), organizationOnly("north"));
        assertEquals(regions("emp1", "emp2", "emp3"), rows("emp1"));
    }

    @Test
    void aRelativeScopeNamesNoOrganizationOrMember() {
        Set<SysOrgGrantScope> stored = Set.copyOf(w.scopes.records());
        for (GrantScope invalid : List.of(new GrantScope(SysOrgGrantScope.SELF_DESCENDANTS, "sales", null),
                new GrantScope(SysOrgGrantScope.SELF_SUBTREE, null, "boss"),
                new GrantScope(SysOrgGrantScope.SELF_ORGANIZATION, "", null),
                new GrantScope("self_unknown", null, null),
                new GrantScope(null, null, null))) {
            assertThrows(ServiceException.class, () -> w.grantTo(members("east"), Set.of(), invalid), invalid.toString());
            assertEquals(stored, Set.copyOf(w.scopes.records()));
        }
    }

    void fullRowRole(String roleId, String grantedTo) {
        w.role(roleId, "A");
        SysPost post = new SysPost(); post.setId(roleId + "Policy"); post.setPostName(roleId); post.setPostType(2);
        post.setDomainId("A"); post.setFullData(1);
        w.posts.records().add(post);
        w.rolePosts.records().add(SysRolePostRlt.builder().id(roleId + "-rlt").roleId(roleId).postId(post.getId())
                .postType(2).build());
        w.grant("organization", grantedTo, roleId, "A");
    }

    @Test
    void scenario9TheViewShowsTheOrganizationsRolesContributorsAndRowsOfEachShare() {
        fullRowRole("auditor", "east1");
        OrganizationShareSource source = w.view("boss").organizationShares().getFirst();
        assertEquals(1, w.view("boss").organizationShares().size());
        assertEquals(new OrganizationShareView("subtree", "company", "company", SysOrgGrantScope.SELF_DESCENDANTS,
                "sales", null), source.share());
        assertEquals(Set.of("east", "east1", "north"), Set.copyOf(source.organizationIds()));
        assertEquals(3, source.coveredUsers());
        Map<String, RoleContribution> roles = source.roles().stream()
                .collect(Collectors.toMap(RoleContribution::roleId, role -> role));
        assertEquals(Set.of("staff", "auditor"), roles.keySet());
        assertEquals(3, roles.get("staff").contributors());
        assertEquals(regions("emp1", "emp2", "emp3"), values(roles.get("staff").rows()));
        assertTrue(roles.get("staff").rows().getFullRowPermissions().isEmpty());
        // The full rows of the managed permission come from the auditor role, given to East-1 only.
        assertEquals("auditor", roles.get("auditor").roleName());
        assertEquals(1, roles.get("auditor").contributors());
        assertEquals(Set.of("*"), roles.get("auditor").rows().getFullRowPermissions());
        assertEquals(Set.of("*"), w.view("boss").managedOrganizationDataPermission().getFullRowPermissions());
        assertTrue(w.view("boss").organizationPaths().keySet().containsAll(Set.of("company", "sales", "east", "east1", "north")));

        // The shared rows are exactly the union of the parts shown.
        UserDataPermission managed = w.view("boss").managedOrganizationDataPermission();
        assertEquals(source.roles().stream().flatMap(role -> role.rows().getRowPermissions().stream())
                .map(RowPermission::getCustomMqlFragment).toList(),
                managed.getRowPermissions().stream().map(RowPermission::getCustomMqlFragment).toList());
        // One staff row condition for the three people, not one per person.
    }

    @Test
    void scenario10OnlyCurrentPeopleContributeAndOnlyOrganizationGrantedRows() {
        ParameterizedRowConditionExecutionTest.user(w, "emp2").setEnable(0);
        w.domainMembers.records().removeIf(member -> member.getUserId().equals("emp3") && member.getDomainId().equals("A"));
        assertEquals(regions("boss", "emp1"), rows("boss"));
        assertEquals(1, w.view("boss").organizationShares().getFirst().coveredUsers());

        // emp1's personal VIP grant, its columns and its APIs stay with emp1.
        ParameterizedRowConditionExecutionTest.user(w, "emp2").setEnable(1);
        w.directRoles.records().add(SysRoleUserRlt.builder().id("d1").userId("emp1").roleId("vip").build());
        assertEquals(Set.of("amount"), w.columns(w.view("boss").effectiveDataPermission()));
        assertFalse(rows("boss").contains("VIP"));
        assertFalse(w.view("boss").effectiveRoles().stream().anyMatch(role -> "vip".equals(role.getId())));
        assertTrue(rows("emp1").contains("VIP"));
        // The covered people's own shares are not followed: East sees East-1, Sales does not see it twice removed
        // through East's share, it sees it as its own descendant only.
        w.organization.deleteGrant(tree("company"), "A");
        w.grantTo(members("east"), Set.of("staff"), relative(SysOrgGrantScope.SELF_DESCENDANTS));
        w.grantTo(members("sales"), Set.of("staff"), organizationOnly("east"));
        assertEquals(regions("boss", "emp1"), rows("boss"), "East's share of East-1 does not reach Sales");
    }

    @Test
    void roleRootsAreWhereTheGrantReachedThePersonAndDirectRolesUseAllMemberships() {
        w.join("boss", "rd");
        String head = w.position("sales", "Head", Set.of("boss"));
        w.grant("position", head, "vip", "A");
        w.grant("subtree", "company", "opsRole", "A");
        w.role("direct", "A");
        w.directRoles.records().add(SysRoleUserRlt.builder().id("d").userId("boss").roleId("direct").build());
        assertEquals(Set.of("sales"), w.permissions.getRoleOrganizationRoots("boss", "A", "vip"));
        assertEquals(Set.of("sales", "rd"), w.permissions.getRoleOrganizationRoots("boss", "A", "opsRole"));
        assertEquals(Set.of("sales", "rd"), w.permissions.getRoleOrganizationRoots("boss", "A", "direct"));
        assertEquals(Set.of(), w.permissions.getRoleOrganizationRoots("boss", "A", "bStaff"));
    }

    @Test
    void organizationCodesFollowTheTreeAndTheSnapshotReportsOnlyCurrentAssignments() {
        w.join("boss", "rd");
        var codes = Map.of("sales", "S", "east", "E", "east1", "E1", "north", "N", "rd", "R", "lab", "L");
        w.units.records().forEach(unit -> unit.setCode(codes.getOrDefault(unit.getId(), unit.getCode())));
        String position = w.position("rd", "Research head", Set.of("boss"));
        var scopes = w.organization.memberCodes(List.of("boss", "emp1"),
                Set.of(io.ontomato.dataengine.service.OrganizationScope.values()), "A");
        assertEquals(List.of("R", "S"), scopes.get("boss").get(io.ontomato.dataengine.service.OrganizationScope.SELF_ORGANIZATION));
        assertEquals(List.of("E","E1","L","N"), scopes.get("boss").get(io.ontomato.dataengine.service.OrganizationScope.SELF_DESCENDANTS));
        assertEquals(List.of("E","E1","L","N","R","S"), scopes.get("boss").get(io.ontomato.dataengine.service.OrganizationScope.SELF_SUBTREE));
        assertEquals(List.of("E"), scopes.get("emp1").get(io.ontomato.dataengine.service.OrganizationScope.SELF_ORGANIZATION));
        assertEquals(List.of("E","E1","N"), w.organization.codesFromRoots(Set.of("sales", "east1"),
                io.ontomato.dataengine.service.OrganizationScope.SELF_DESCENDANTS, "A"));
        var snapshot = new MemberIdentitySnapshotLookup(
                w.domainMembers.proxy(io.ontomato.dataengine.dao.sys.SysDomainMembershipDao.class), w.permissions, w.organization)
                .snapshot(new io.ontomato.dataengine.service.QueryAccessService.GrantUser("boss","A"),"A");
        var json = com.alibaba.fastjson2.JSON.parseObject(snapshot.toJSONString());
        assertEquals(List.of("R","S"), json.getJSONArray("organizations").stream()
                .map(x -> com.alibaba.fastjson2.JSONObject.from(x).getString("code")).toList());
        assertEquals(position, json.getJSONArray("positions").getJSONObject(0).getString("id"));
        assertEquals("rd", json.getJSONArray("positions").getJSONObject(0).getString("orgId"));
    }

}
