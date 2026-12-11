package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelRefusal;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.service.sys.panel.OrganizationGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionAttributeGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.RoleGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.function.Supplier;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Product-layer panel owner endpoints for the four governance pages:
 * Members ({@code platform:User}), User attributes ({@code platform:PermissionAttribute}), Roles ({@code platform:Role}),
 * Permission Policies ({@code platform:PermissionPolicy}), and Organization
 * ({@code platform:OrgUnit}, {@code platform:OrgMembership}, {@code platform:OrgPosition}, {@code platform:OrgGrant}).
 *
 * <p>Endpoints return the standard owner envelope
 * ({@code success}, {@code data}, or refusal {@code code}/{@code message}/{@code errors}).
 */
@RestController
@RequestMapping("/panel/governance")
@RequiredArgsConstructor
public class GovernancePanelController {

    private final UserGovernancePanelSvc userPanelSvc;
    private final RoleGovernancePanelSvc rolePanelSvc;
    private final PermissionPolicyGovernancePanelSvc policyPanelSvc;
    private final OrganizationGovernancePanelSvc orgPanelSvc;
    private final PermissionAttributeGovernancePanelSvc attributePanelSvc;
    private final CapabilityDefinitions definitions;

    // -------------------------------------------------------------------------
    // platform:User
    // -------------------------------------------------------------------------
    @ManagementEndpoint(UserController.Operations.READ)
    @PostMapping("/users/record")
    public JSONObject userRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> userPanelSvc.record(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(UserController.Operations.SAVE)
    @PostMapping("/users/save")
    public JSONObject saveUser(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> userPanelSvc.save(domainId(), unwrapSavePayload(body), copy(lang)));
    }

    @ManagementEndpoint(UserController.Operations.REMOVE)
    @PostMapping("/users/remove")
    public JSONObject removeUser(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> userPanelSvc.delete(domainId(), safe(body).getString("id"), copy(lang)));
    }

    @ManagementEndpoint(UserController.Operations.RESET_PASSWORD)
    @PostMapping("/users/reset-password")
    public JSONObject resetUserPassword(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return userPanelSvc.resetPassword(domainId(), req.getString("id"), req.getString("newPassword"), copy(lang));
        });
    }
    @ManagementEndpoint(UserController.Operations.ADD)
    @PostMapping("/users/add-member")
    public JSONObject addUserMember(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return userPanelSvc.addToDomain(
                    domainId(),
                    req.getString("userId"),
                    req.getString("loginCode"),
                    stringList(req.get("roleIds")),
                    copy(lang));
        });
    }
    @ManagementEndpoint(UserController.Operations.API_KEY_REVOKE)
    @PostMapping("/users/revoke-api-key")
    public JSONObject revokeApiKey(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> userPanelSvc.revokeApiKey(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(UserController.Operations.API_KEYS_INSPECT)
    @PostMapping("/users/api-key/batch/inspect")
    public JSONObject inspectApiKeyBatch(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> {
            JSONObject req = safe(body);
            return userPanelSvc.inspectApiKeyBatch(
                    domainId(),
                    req.getString("scope"),
                    stringList(req.get("userIds")),
                    Boolean.TRUE.equals(req.getBoolean("regenerate")),
                    copy(lang));
        });
    }

    @ManagementEndpoint(UserController.Operations.API_KEYS_ISSUE_BATCH)
    @PostMapping("/users/issue-api-key-batch")
    public JSONObject issueApiKeyBatch(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body, HttpServletRequest request) {
        CredentialDelivery.requireInteractiveLogin(request);
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return userPanelSvc.issueApiKeyBatch(
                    domainId(),
                    req.getString("scope"),
                    stringList(req.get("userIds")),
                    Boolean.TRUE.equals(req.getBoolean("regenerate")),
                    copy(lang));
        });
    }

    // -------------------------------------------------------------------------
    // platform:PermissionAttribute
    // -------------------------------------------------------------------------
    @ManagementEndpoint(UserController.Operations.ATTRIBUTES_READ)
    @PostMapping("/permission-attributes/record")
    public JSONObject permissionAttributeRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> attributePanelSvc.record(domainId(), safe(body).getString("id"), copy(lang)));
    }

    @ManagementEndpoint(UserController.Operations.ATTRIBUTES_DEFINE)
    @PostMapping("/permission-attributes/save")
    public JSONObject savePermissionAttribute(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> attributePanelSvc.save(domainId(), curUser().getId(), unwrapSavePayload(body), copy(lang)));
    }

    @ManagementEndpoint(UserController.Operations.ATTRIBUTES_DEFINE)
    @PostMapping("/permission-attributes/delete")
    public JSONObject deletePermissionAttribute(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> attributePanelSvc.delete(domainId(), curUser().getId(), safe(body).getString("id"), copy(lang)));
    }

    // -------------------------------------------------------------------------
    // platform:Role
    // -------------------------------------------------------------------------
    @ManagementEndpoint(RoleController.Operations.READ)
    @PostMapping("/roles/options")
    public JSONObject roleOptions(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
        return run(() -> rolePanelSvc.options(domainId(), copy(lang)));
    }
    @ManagementEndpoint(RoleController.Operations.READ)
    @PostMapping("/roles/record")
    public JSONObject roleRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> rolePanelSvc.record(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(RoleController.Operations.SAVE)
    @PostMapping("/roles/add-members")
    public JSONObject addRoleMembers(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return rolePanelSvc.addMembers(domainId(), req.getString("id"), stringList(req.get("userIds")), copy(lang));
        });
    }

    @ManagementEndpoint(RoleController.Operations.SAVE)
    @PostMapping("/roles/remove-members")
    public JSONObject removeRoleMembers(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return rolePanelSvc.removeMembers(domainId(), req.getString("id"), stringList(req.get("userIds")), copy(lang));
        });
    }

    @ManagementEndpoint(RoleController.Operations.SAVE)
    @PostMapping("/roles/add-policies")
    public JSONObject addRolePolicies(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return rolePanelSvc.addPolicies(domainId(), req.getString("id"), stringList(req.get("policyIds")), copy(lang));
        });
    }

    @ManagementEndpoint(RoleController.Operations.SAVE)
    @PostMapping("/roles/remove-policies")
    public JSONObject removeRolePolicies(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return rolePanelSvc.removePolicies(domainId(), req.getString("id"), stringList(req.get("policyIds")), copy(lang));
        });
    }
    @ManagementEndpoint(RoleController.Operations.SAVE)
    @PostMapping("/roles/save")
    public JSONObject saveRole(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> rolePanelSvc.save(domainId(), unwrapSavePayload(body), copy(lang)));
    }

    @ManagementEndpoint(RoleController.Operations.DELETE)
    @PostMapping("/roles/delete")
    public JSONObject deleteRole(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> rolePanelSvc.delete(domainId(), safe(body).getString("id"), copy(lang)));
    }

    // -------------------------------------------------------------------------
    // platform:PermissionPolicy
    // -------------------------------------------------------------------------
    @ManagementEndpoint(AuthorizationPolicies.READ)
    @PostMapping("/policies/record")
    public JSONObject policyRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> policyPanelSvc.record(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(AuthorizationPolicies.READ)
    @PostMapping("/policies/usage")
    public JSONObject policyUsage(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> policyPanelSvc.usage(domainUser(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(AuthorizationPolicies.CHANGE)
    @PostMapping("/policies/save")
    public JSONObject savePolicy(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> policyPanelSvc.save(domainUser(), unwrapSavePayload(body), copy(lang)));
    }

    @ManagementEndpoint(AuthorizationPolicies.CHANGE)
    @PostMapping("/policies/delete")
    public JSONObject deletePolicy(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> policyPanelSvc.delete(domainId(), safe(body).getString("id"), copy(lang)));
    }

    // -------------------------------------------------------------------------
    // platform:OrgUnit / platform:OrgMembership / platform:OrgPosition / platform:OrgGrant
    // -------------------------------------------------------------------------
    @ManagementEndpoint(OrganizationController.Operations.READ)
    @PostMapping("/org-units/record")
    public JSONObject orgUnitRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> orgPanelSvc.unitRecord(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(OrganizationController.Operations.UNIT_SAVE)
    @PostMapping("/org-units/save")
    public JSONObject saveOrgUnit(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return orgPanelSvc.saveUnit(domainId(), req.getString("id"), req, copy(lang));
        });
    }
    @ManagementEndpoint(OrganizationController.Operations.READ)
    @PostMapping("/org-units/delete/inspect")
    public JSONObject inspectOrgUnitDelete(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> orgPanelSvc.inspectUnitDelete(domainId(), safe(body).getString("id"), copy(lang)));
    }

    @ManagementEndpoint(OrganizationController.Operations.UNIT_DELETE)
    @PostMapping("/org-units/delete")
    public JSONObject deleteOrgUnit(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> orgPanelSvc.deleteUnit(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(OrganizationController.Operations.MEMBERSHIP_ADD)
    @PostMapping("/org-units/add-member")
    public JSONObject addOrgUnitMember(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return orgPanelSvc.addUnitMember(domainId(), req.getString("id"), req.getString("userId"), copy(lang));
        });
    }
    @ManagementEndpoint(OrganizationController.Operations.READ)
    @PostMapping("/org-memberships/record")
    public JSONObject orgMembershipRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> orgPanelSvc.membershipRecord(domainId(), safe(body).getString("id"), copy(lang)));
    }

    @ManagementEndpoint(OrganizationController.Operations.MEMBERSHIP_LOCK)
    @PostMapping("/org-memberships/set-locked")
    public JSONObject setOrgMembershipLocked(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return orgPanelSvc.setMembershipLocked(domainId(), req.getString("id"), req.getBoolean("locked"), copy(lang));
        });
    }
    @ManagementEndpoint(OrganizationController.Operations.READ)
    @PostMapping("/org-memberships/remove/inspect")
    public JSONObject inspectOrgMembershipRemove(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> orgPanelSvc.inspectMembershipRemove(domainId(), safe(body).getString("id"), copy(lang)));
    }

    @ManagementEndpoint(OrganizationController.Operations.MEMBERSHIP_REMOVE)
    @PostMapping("/org-memberships/remove")
    public JSONObject removeOrgMembership(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> orgPanelSvc.removeMembership(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(OrganizationController.Operations.READ)
    @PostMapping("/org-positions/record")
    public JSONObject orgPositionRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> orgPanelSvc.positionRecord(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(OrganizationController.Operations.POSITION_SAVE)
    @PostMapping("/org-positions/save")
    public JSONObject saveOrgPosition(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return orgPanelSvc.savePosition(domainId(), req.getString("id"), req, copy(lang));
        });
    }
    @ManagementEndpoint(OrganizationController.Operations.READ)
    @PostMapping("/org-positions/delete/inspect")
    public JSONObject inspectOrgPositionDelete(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> orgPanelSvc.inspectPositionDelete(domainId(), safe(body).getString("id"), copy(lang)));
    }

    @ManagementEndpoint(OrganizationController.Operations.POSITION_DELETE)
    @PostMapping("/org-positions/delete")
    public JSONObject deleteOrgPosition(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> orgPanelSvc.deletePosition(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(OrganizationController.Operations.READ)
    @PostMapping("/org-grants/record")
    public JSONObject orgGrantRecord(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return run(() -> orgPanelSvc.grantRecord(domainId(), safe(body).getString("id"), copy(lang)));
    }
    @ManagementEndpoint(OrganizationController.Operations.GRANT_SAVE)
    @PostMapping("/org-grants/save")
    public JSONObject saveOrgGrant(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> {
            JSONObject req = safe(body);
            return orgPanelSvc.saveGrant(domainId(), req.getString("id"), req, copy(lang));
        });
    }

    @ManagementEndpoint(OrganizationController.Operations.GRANT_DELETE)
    @PostMapping("/org-grants/delete")
    public JSONObject deleteOrgGrant(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody(required = false) JSONObject body) {
        return runReceipt(() -> orgPanelSvc.deleteGrant(domainId(), safe(body).getString("id"), copy(lang)));
    }

    // -------------------------------------------------------------------------
    // Helpers
    // -------------------------------------------------------------------------

    private JSONObject runReceipt(Supplier<Object> action) {
        try {
            Object data = action.get();
            return JSONObject.of("kind", "success", "data", data == null ? JSONObject.of() : data);
        } catch (OwnerRefusal e) {
            return refusalReceipt(e);
        } catch (ResponseStatusException e) {
            String code = statusRefusalCode(e);
            String message = e.getReason() != null ? e.getReason() : (e.getMessage() != null ? e.getMessage() : code);
            return JSONObject.of("kind", "refusal", "code", code, "message", message);
        }
    }

    private static JSONObject refusalReceipt(OwnerRefusal refusal) {
        String message = refusal.getMessage() != null ? refusal.getMessage() : refusal.code();
        JSONObject receipt = JSONObject.of("kind", "refusal", "code", refusal.code(), "message", message);
        List<ObjectNode> fieldErrors = refusal instanceof GovernancePanelRefusal governance
                ? governance.fieldErrors()
                : refusal instanceof OwnerFieldRefusal field ? field.errors() : List.of();
        if (!fieldErrors.isEmpty()) {
            JSONArray array = new JSONArray();
            for (ObjectNode error : fieldErrors) {
                array.add(JSONObject.parseObject(error.toString()));
            }
            receipt.put("errors", array);
        }
        return receipt;
    }

    private static String statusRefusalCode(ResponseStatusException e) {
        return e.getStatusCode().value() == HttpStatus.FORBIDDEN.value()
                ? "FORBIDDEN"
                : e.getStatusCode().value() == HttpStatus.NOT_FOUND.value()
                        ? "POLICY_NOT_FOUND"
                        : "POLICY_INVALID_INPUT";
    }

    private JSONObject run(Supplier<Object> action) {
        JSONObject ret = new JSONObject();
        try {
            ret.put("data", action.get());
            ret.put("success", true);
        } catch (ResponseStatusException e) {
            new GovernancePanelRefusal(
                    statusRefusalCode(e), e.getReason() != null ? e.getReason() : e.getMessage()).writeTo(ret);
        }
        return ret;
    }

    private User curUser() {
        User user = SystemUtils.getCurUser();
        SystemUtils.assertNotEmpty(user, GovernanceRefusals.currentCopy().get("auth.error.credentialExpired"));
        return user;
    }

    private String domainId() {
        return domainUser().getDomainId();
    }

    private User domainUser() {
        User user = curUser();
        if (SystemUtils.isEmpty(user.getDomainId())) throw GovernanceRefusals.domainContextRequired();
        return user;
    }

    private GovernancePanelCopy copy(String lang) {
        return GovernancePanelCopy.of(lang);
    }

    private static JSONObject safe(JSONObject body) {
        return body == null ? new JSONObject() : body;
    }

    static JSONObject unwrapSavePayload(JSONObject body) {
        JSONObject req = safe(body);
        JSONObject values = req.getJSONObject("values");
        if (values == null) return req;
        JSONObject merged = new JSONObject(values);
        merged.remove("id");
        if (req.containsKey("id")) {
            merged.put("id", req.get("id"));
        }
        if (req.containsKey("submittedFields")) {
            merged.put("submittedFields", req.get("submittedFields"));
        }
        if (req.containsKey("entryCompanionChanges")) {
            merged.put("entryCompanionChanges", req.get("entryCompanionChanges"));
        }
        return merged;
    }

    static int positiveInt(Integer value, int fallback) {
        return value != null && value > 0 ? value : fallback;
    }

    static int clampPageSize(Integer value, int fallback) {
        if (value == null || value <= 0) return fallback;
        return Math.min(value, 200);
    }

    private static Collection<?> collectionOf(Object value) {
        return value instanceof Collection<?> collection ? collection : List.of();
    }

    static List<String> stringList(Object value) {
        if (!(value instanceof Collection<?> items)) return List.of();
        List<String> list = new ArrayList<>();
        for (Object item : items) {
            if (item instanceof String s && !s.isBlank()) list.add(s.trim());
        }
        return list;
    }
}
