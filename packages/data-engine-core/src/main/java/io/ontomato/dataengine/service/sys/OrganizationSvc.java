package io.ontomato.dataengine.service.sys;

import java.util.LinkedHashSet;
import java.util.Collection;
import java.util.List;
import io.ontomato.dataengine.service.OntologyNeighborFacts;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory;
import io.ontomato.dataengine.service.OrganizationScope;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;

import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.service.sys.bean.OrganizationRoleGrantView;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;

public interface OrganizationSvc {

    /**
     * Complete editable state of one organization position, saved as a whole. The assignees are required: an
     * absent list is rejected rather than read as "clear it"; an empty list does clear it.
     */
    record PositionDraft(String id, String orgId, String name, String description, Set<String> assigneeIds) {}

    /**
     * The complete organizations of one user in the current domain. orgIds is required; an empty list ends every
     * membership of the user there, which is refused while one of them is locked.
     */
    record UserMemberships(String userId, List<String> orgIds) {}

    /**
     * Who an organization grant is given to: the members of an organization (organization), the members of an
     * organization and its descendants (subtree), or the holders of a position (position).
     */
    record GrantRecipient(String grantType, String sourceId) {
        public String id() { return grantType + ":" + sourceId; }
    }

    /**
     * Organization data shared with a recipient: the members of an organization (organization), of an organization
     * and its descendants (subtree), the holders of a position in the position's organization (position), or one
     * member in the context of one organization (member: targetId is the organization, userId the member). The
     * relative self_descendants, self_subtree and self_organization have neither targetId nor userId and are taken
     * at each recipient's own base organizations (see {@link io.ontomato.dataengine.dao.sys.SysOrgGrantScope}).
     */
    record GrantScope(String scopeType, String targetId, String userId) {}

    /**
     * Complete state of one organization grant, saved as a whole. original is the recipient being edited, absent for
     * a new grant; roleIds and scopes are required, and an empty list clears them.
     */
    record GrantDraft(GrantRecipient original, GrantRecipient recipient, Set<String> roleIds, Set<GrantScope> scopes) {}

    /**
     * Display names for the organizations and positions an authorization result refers to: each organization's
     * names from the root, and each position's organization path followed by the position name.
     */
    record OrganizationNames(Map<String, List<String>> organizationPaths, Map<String, List<String>> positionPaths) {}

    /**
     * What one share contributes: the organizations its scope covers, the number of current people in them, and
     * for each role that organization grants give those people the current people it is given to.
     */
    record SharedScopeCoverage(
            OrganizationShareView share,
            List<String> organizationIds,
            int coveredUsers,
            Map<String, Set<String>> contributorsByRole) {}

    /** The organization role grants and data shares that currently reach one user. */
    record UserOrganizationAuthorization(
            List<OrganizationRoleGrantView> grants,
            Supplier<List<OrganizationShareView>> shareSource,
            Set<String> membershipRoots,
            Map<String, Set<String>> grantRootsByRole) {

        public List<OrganizationShareView> shares() {
            return shareSource.get();
        }

        /** A direct domain role reaches every membership; an organization grant only its actual contexts. */
        public Set<String> rootsForRole(String roleId, Collection<String> directRoleIds) {
            return directRoleIds.contains(roleId) ? membershipRoots : grantRootsByRole.getOrDefault(roleId, Set.of());
        }


        public Set<String> roleIds() {
            return grants.stream().map(OrganizationRoleGrantView::roleId)
                    .collect(java.util.stream.Collectors.toCollection(LinkedHashSet::new));
        }
    }

    record UnitFact(String id, String code, String name) {}
    record PositionFact(String id, String name, String orgId) {}
    record MemberFacts(List<UnitFact> organizations, List<PositionFact> positions) {}

    MemberFacts memberFacts(String userId, String domainId);
    Map<String, Map<OrganizationScope, List<String>>> memberCodes(Collection<String> userIds, Set<OrganizationScope> scopes, String domainId);
    List<String> codesFromRoots(Collection<String> roots, OrganizationScope scope, String domainId);

    /** Active domain users holding each requested role via organization or position role grants. */
    Map<String, Set<String>> roleUsersFromOrganizationGrants(String domainId, Set<String> roleIds);

    OrganizationSnapshot getSnapshot(String domainId);

    /**
     * Validate and insert a complete mapped row in the caller's replacement transaction. The caller supplies the
     * target domain and ID, and has already saved any parent unit. A refusal applies to the supplied row.
     */
    String insertDomainConfigUnit(SysOrgUnit row);

    /** Same transaction and mapping contract as the unit insert. The domain member and unit must be saved. */
    String insertDomainConfigMembership(SysOrgMembership row);

    /** Same transaction and mapping contract as the unit insert. The unit must be saved. */
    String insertDomainConfigPosition(SysOrgPosition row);

    /** Same transaction and mapping contract as the unit insert. The position and membership must be saved. */
    String insertDomainConfigAssignment(SysOrgPositionAssignment row);

    /** Same transaction and mapping contract as the unit insert. The recipient and role must be saved. */
    String insertDomainConfigRoleGrant(SysOrgRoleGrant row);

    /** Same transaction and mapping contract as the unit insert. The recipient and any named targets must be saved. */
    String insertDomainConfigGrantScope(SysOrgGrantScope row);

    MemberOrganizationDirectory.Counts countGraphRecords(String domainId);

    record NamedGrantRecipient(GrantRecipient recipient, String sourceName) {
        public MemberOrganizationDirectory.GrantInstance instance() {
            return new MemberOrganizationDirectory.GrantInstance(recipient.id(), recipient.grantType(), recipient.sourceId(), sourceName);
        }
    }

    List<MemberOrganizationDirectory.UnitInstance> unitInstances(String domainId);
    List<MemberOrganizationDirectory.PositionInstance> positionInstances(String domainId);
    List<NamedGrantRecipient> namedGrantRecipients(String domainId);

    List<MemberOrganizationDirectory.UnitInstance> unitCenter(String domainId, String id);
    List<MemberOrganizationDirectory.PositionInstance> positionCenter(String domainId, String id);
    OntologyNeighborFacts unitChildLinks(String domainId, String centerId, boolean outgoing, boolean incoming);
    OntologyNeighborFacts unitPositionLinks(String domainId, String centerId, boolean outgoing);
    OntologyNeighborFacts memberLinks(String domainId, MemberOrganizationDirectory.MemberRelation relation, String centerId, boolean outgoing);
    Set<String> linkedMemberIds(String domainId, MemberOrganizationDirectory.MemberRelation relation, String targetId);
    List<NamedGrantRecipient> namedGrantRecipient(String domainId, String grantId);
    MemberOrganizationDirectory.GrantNeighbors grantRecipientLinks(String domainId, String centerId, boolean outgoing, boolean position);
    MemberOrganizationDirectory.GrantNeighbors grantRoleLinks(String domainId, String centerId, boolean outgoing);
    Set<String> linkedGrantRoleIds(String domainId, String grantId);

    /** Cascade impact of deleting an organization unit and its entire subtree. */
    record OrgUnitDeleteImpact(
            String orgId,
            String unitName,
            int descendantCount,
            int memberCount,
            int positionCount,
            int grantCount,
            int sharedScopeCount) {}

    String saveOrgUnit(SysOrgUnit unit, String domainId);

    /** Returns the subtree cascade impact of deleting the given organization unit. */
    OrgUnitDeleteImpact inspectDeleteOrgUnit(String orgId, String domainId);

    /**
     * Acquires the domain tree, organization unit, and position row locks in global lock order so a caller
     * running directory reconciliation inside an active transaction reads and mutates a consistent tree.
     */
    void lockDomainForDirectorySync(String domainId);

    /**
     * Deletes an organization unit and its entire subtree bottom-up in a single transaction, removing all
     * memberships (including locked ones), positions and assignments, grants owned by deleted units or positions,
     * and shared data scopes referencing them.
     */
    void deleteOrgUnit(String orgId, String domainId);

    /** Adds the user to the organization, unlocked; an existing membership keeps its lock and assignments. */
    void saveMembership(String userId, String orgId, String domainId);

    /**
     * Ends the user's membership of one organization together with every assignment to that organization's positions.
     * A locked membership is refused until it is unlocked.
     */
    void removeMembership(String userId, String orgId, String domainId);

    /** Locks or unlocks the user's existing membership of the organization. */
    void setMembershipLocked(String userId, String orgId, boolean locked, String domainId);

    /**
     * Sets the complete memberships of each listed user, in one transaction: a kept membership keeps its lock and
     * assignments, a new one is unlocked, and an ended one ends together with the user's assignments to that
     * organization's positions. A locked membership left out refuses the whole request; users not listed are left
     * unchanged. Returns the number of listed users whose memberships changed.
     */
    int replaceMemberships(List<UserMemberships> memberships, String domainId);

    String savePosition(PositionDraft position, String domainId);

    /**
     * Deletes a position without assignees together with its own grant (roles and shared data scopes); refused while
     * another grant's shared data scope names the position.
     */
    void deletePosition(String positionId, String domainId);

    OrganizationNames names(Collection<String> orgIds, Collection<String> positionIds, String domainId);

    void saveGrant(GrantDraft grant, String domainId);

    void deleteGrant(GrantRecipient recipient, String domainId);

    UserOrganizationAuthorization getUserAuthorization(String userId, String domainId);

    /**
     * The coverage of each share, in order. Only grants reaching a person through the organization context of the
     * scope count, and only people whose account is usable in the domain.
     */
    List<SharedScopeCoverage> getSharedGrantCoverages(List<OrganizationShareView> shares, String domainId);

    void deleteUserRelations(Set<String> userIds, String domainId);
}
