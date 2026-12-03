package io.ontomato.dataengine.controller.sys;

import java.util.List;

import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.controller.bean.IdVo;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementOperations.Access;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.util.SystemUtils;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import lombok.RequiredArgsConstructor;

@Tag(name = "Organization Permission Management")
@RestController
@RequestMapping("/organization")
@RequiredArgsConstructor
public class OrganizationController {

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        static final String READ = io.ontomato.dataengine.controller.GovernanceDirectoryController.ORGANIZATION_READ;
        static final String UNIT_SAVE = "organization.units.save";
        static final String UNIT_DELETE = "organization.units.delete";
        static final String MEMBERSHIP_ADD = "organization.memberships.add";
        static final String MEMBERSHIP_REMOVE = "organization.memberships.remove";
        static final String MEMBERSHIP_LOCK = "organization.memberships.lock";
        static final String MEMBERSHIPS_REPLACE = "organization.memberships.replace";
        static final String POSITION_SAVE = "organization.positions.save";
        static final String POSITION_DELETE = "organization.positions.delete";
        static final String GRANT_SAVE = "organization.grants.save";
        static final String GRANT_DELETE = "organization.grants.delete";

        @Override
        public List<ManagementOperations.Operation> managementOperations() {
            return List.of(
                    new ManagementOperations.Operation(UNIT_SAVE, "Manage organization units", Access.CHANGE),
                    new ManagementOperations.Operation(UNIT_DELETE, "Delete organization units", Access.CHANGE),
                    new ManagementOperations.Operation(MEMBERSHIP_ADD, "Add organization members", Access.CHANGE),
                    new ManagementOperations.Operation(MEMBERSHIP_REMOVE, "Remove organization members", Access.CHANGE),
                    new ManagementOperations.Operation(MEMBERSHIP_LOCK, "Set organization member lock status", Access.CHANGE),
                    new ManagementOperations.Operation(MEMBERSHIPS_REPLACE, "Replace organization memberships", Access.CHANGE),
                    new ManagementOperations.Operation(POSITION_SAVE, "Manage organization positions", Access.CHANGE),
                    new ManagementOperations.Operation(POSITION_DELETE, "Delete organization positions", Access.CHANGE),
                    new ManagementOperations.Operation(GRANT_SAVE, "Manage organization grants", Access.CHANGE),
                    new ManagementOperations.Operation(GRANT_DELETE, "Revoke organization grants", Access.CHANGE));
        }
    }

    public record MembershipRequest(String userId, String orgId) {}

    /** locked is required: a request without it is rejected, never read as "unlock". */
    public record MembershipLockRequest(String userId, String orgId, Boolean locked) {}

    private final OrganizationSvc organizationSvc;

    @Operation(summary = "Get the organization permission configuration of the current domain")
    @ManagementEndpoint(Operations.READ)
    @GetMapping("/snapshot")
    public R<OrganizationSnapshot> getSnapshot() {
        return R.ok(organizationSvc.getSnapshot(domainId()));
    }

    @Operation(summary = "Save organization unit")
    @ManagementEndpoint(Operations.UNIT_SAVE)
    @PostMapping("/unit/save")
    public R<String> saveUnit(@RequestBody SysOrgUnit unit) {
        return R.ok(organizationSvc.saveOrgUnit(unit, domainId()));
    }

    @Operation(summary = "Delete organization unit")
    @ManagementEndpoint(Operations.UNIT_DELETE)
    @PostMapping("/unit/delete")
    public R<Boolean> deleteUnit(@RequestBody IdVo id) {
        organizationSvc.deleteOrgUnit(id.getId(), domainId());
        return R.ok(true);
    }

    @Operation(summary = "Add a user to an organization")
    @ManagementEndpoint(Operations.MEMBERSHIP_ADD)
    @PostMapping("/membership/save")
    public R<Boolean> saveMembership(@RequestBody MembershipRequest request) {
        organizationSvc.saveMembership(request.userId(), request.orgId(), domainId());
        return R.ok(true);
    }

    @Operation(summary = "Remove a user from an organization together with the user's positions there; a locked "
            + "membership must be unlocked first")
    @ManagementEndpoint(Operations.MEMBERSHIP_REMOVE)
    @PostMapping("/membership/remove")
    public R<Boolean> removeMembership(@RequestBody MembershipRequest request) {
        organizationSvc.removeMembership(request.userId(), request.orgId(), domainId());
        return R.ok(true);
    }

    @Operation(summary = "Lock or unlock a user's membership of an organization")
    @ManagementEndpoint(Operations.MEMBERSHIP_LOCK)
    @PostMapping("/membership/lock")
    public R<Boolean> setMembershipLocked(@RequestBody MembershipLockRequest request) {
        SystemUtils.assertTrue(request.locked() != null, "locked is required: true to lock, false to unlock!");
        organizationSvc.setMembershipLocked(request.userId(), request.orgId(), request.locked(), domainId());
        return R.ok(true);
    }

    @Operation(summary = "Set the complete organization memberships of each listed user in one transaction; returns "
            + "how many of them changed. A locked membership left out refuses the whole request")
    @ManagementEndpoint(Operations.MEMBERSHIPS_REPLACE)
    @PostMapping("/membership/replace")
    public R<Integer> replaceMemberships(@RequestBody List<OrganizationSvc.UserMemberships> memberships) {
        return R.ok(organizationSvc.replaceMemberships(memberships, domainId()));
    }

    @Operation(summary = "Save the complete state of an organization position: profile and assignees")
    @ManagementEndpoint(Operations.POSITION_SAVE)
    @PostMapping("/position/state/save")
    public R<String> savePositionState(@RequestBody OrganizationSvc.PositionDraft position) {
        return R.ok(organizationSvc.savePosition(position, domainId()));
    }

    @Operation(summary = "Delete organization position")
    @ManagementEndpoint(Operations.POSITION_DELETE)
    @PostMapping("/position/delete")
    public R<Boolean> deletePosition(@RequestBody IdVo id) {
        organizationSvc.deletePosition(id.getId(), domainId());
        return R.ok(true);
    }

    @Operation(summary = "Save the complete state of an organization grant: recipient, roles and shared data scopes")
    @ManagementEndpoint(Operations.GRANT_SAVE)
    @PostMapping("/grant/save")
    public R<Boolean> saveGrant(@RequestBody OrganizationSvc.GrantDraft grant) {
        organizationSvc.saveGrant(grant, domainId());
        return R.ok(true);
    }

    @Operation(summary = "Delete an organization grant with its roles and shared data scopes")
    @ManagementEndpoint(Operations.GRANT_DELETE)
    @PostMapping("/grant/delete")
    public R<Boolean> deleteGrant(@RequestBody OrganizationSvc.GrantRecipient recipient) {
        organizationSvc.deleteGrant(recipient, domainId());
        return R.ok(true);
    }

    private String domainId() {
        User user = SystemUtils.getCurUser();
        SystemUtils.assertNotEmpty(user, "Current user not found!");
        SystemUtils.assertParamNotEmpty(user.getDomainId(), "domainId");
        return user.getDomainId();
    }
}
