package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ManagementGroupGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.LinkedHashMap;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/platform/governance/policy-configuration")
@RequiredArgsConstructor
public class PolicyConfigurationController {
    private final AuthorizationPolicies policies;
    private final AuthorizationService authorization;
    private final SaTokenIdentityService identity;
    private final PostPermissionSvc dataPermissions;

    public record Policy(String policyId) {}
    public record ManagementSelection(String policyId, List<ManagementGroupGrant> groups) {}
    public record Rule(String id) {}

    @GetMapping("/management-catalog")
    @ManagementEndpoint(AuthorizationPolicies.READ)
    public R<List<AuthorizationPolicies.ManagementGroupCatalogEntry>> managementCatalog(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
        return R.ok(policies.managementGroupCatalog(GovernancePanelCopy.of(lang)));
    }

    @PostMapping("/management")
    @ManagementEndpoint(AuthorizationPolicies.READ)
    public R<List<ManagementGroupGrant>> management(@RequestBody Policy input) {
        return R.ok(policies.listManagementGroupGrants(subject(), input.policyId()));
    }

    @PostMapping("/management/replace")
    @ManagementEndpoint(AuthorizationPolicies.CHANGE)
    public R<Boolean> replaceManagement(@RequestBody ManagementSelection input) {
        if (input == null || input.groups() == null) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Management groups are required.");
        }
        var groups = new LinkedHashMap<String, ManagementOperations.Access>();
        for (var grant : input.groups()) {
            if (grant == null || grant.groupId() == null || grant.access() == null) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Management groupId and access are required.");
            }
            if (groups.putIfAbsent(grant.groupId(), grant.access()) != null) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Duplicate group_id " + grant.groupId() + " for policy_id " + input.policyId());
            }
        }
        policies.replaceManagementGroups(subject(), input.policyId(), groups);
        return R.ok(true);
    }

    @PostMapping("/objects")
    @ManagementEndpoint(AuthorizationPolicies.READ)
    public R<List<ObjectGrant>> objects(@RequestBody Policy input) {
        return R.ok(policies.listObjectGrants(subject(), input.policyId()));
    }

    @PostMapping("/data")
    @ManagementEndpoint(AuthorizationPolicies.READ)
    public R<List<SysDataPermission>> data(@RequestBody Policy input) {
        return R.ok(dataPermissions.getAllDataPermissionByPostId(input.policyId(), identity.getCurrentUser().getDomainId()));
    }

    @PostMapping("/data/save")
    @ManagementEndpoint(AuthorizationPolicies.CHANGE)
    public R<String> saveData(@RequestBody SysDataPermission input) {
        return R.ok(dataPermissions.saveOrUpdateDataPermission(input, identity.getCurrentUser().getDomainId()));
    }

    @PostMapping("/data/delete")
    @ManagementEndpoint(AuthorizationPolicies.CHANGE)
    public R<Boolean> deleteData(@RequestBody Rule input) {
        dataPermissions.deleteDataPermissionById(input.id(), identity.getCurrentUser().getDomainId());
        return R.ok(true);
    }

    private AuthorizationService.SubjectContext subject() {
        var actor = identity.getCurrentUser();
        return authorization.resolveSubject(new VerifiedIdentity(actor.getDomainId(),
                identity.workbenchSubjectId(actor), CredentialLimit.UNRESTRICTED));
    }
}
