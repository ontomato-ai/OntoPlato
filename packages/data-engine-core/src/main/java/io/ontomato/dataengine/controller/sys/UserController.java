package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;

import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import java.util.List;
import java.util.Map;
import java.util.Set;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.bean.PageCdt;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementOperations.Access;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeCatalog;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeImport;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.impl.PermissionAttributeSources;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.service.sys.bean.UserBatchItem;
import io.ontomato.dataengine.service.sys.bean.UserBatchResult;
import io.ontomato.dataengine.service.sys.bean.ApiKeyBatchResult;
import io.ontomato.dataengine.service.sys.bean.UserInfo;
import io.ontomato.dataengine.util.SystemUtils;


import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;

@Tag(name = "Role Management")
@RestController
@Owned
@RequestMapping("/user")
@RequiredArgsConstructor
public class UserController {

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        static final String READ = io.ontomato.dataengine.controller.GovernanceDirectoryController.MEMBERS_READ;
        static final String ACCOUNT_LOOKUP = "members.accounts.lookup";
        static final String EFFECTIVE_PERMISSIONS_READ = "members.effective-permissions.read";
        static final String ATTRIBUTES_READ = "members.permission-attributes.read";
        static final String API_KEYS_INSPECT = "members.api-keys.inspect";
        static final String SAVE = "members.save";
        static final String REMOVE = "members.remove";
        static final String ADD = "members.add";
        static final String IMPORT = "members.import";
        static final String RESET_PASSWORD = "members.password.reset";
        static final String ATTRIBUTES_IMPORT = "members.permission-attributes.import";
        static final String ATTRIBUTES_DEFINE = "members.permission-attributes.define";
        static final String API_KEY_REVOKE = "members.api-keys.revoke";
        static final String API_KEYS_ISSUE_BATCH = "members.api-keys.issue-batch";

        @Override
        public List<ManagementOperations.Operation> managementOperations() {
            return List.of(
                    new ManagementOperations.Operation(ACCOUNT_LOOKUP, "Look up member accounts", Access.READ),
                    new ManagementOperations.Operation(EFFECTIVE_PERMISSIONS_READ, "View effective member permissions", Access.READ),
                    new ManagementOperations.Operation(ATTRIBUTES_READ, "View member permission attributes", Access.READ),
                    new ManagementOperations.Operation(API_KEYS_INSPECT, "View member API keys", Access.READ),
                    new ManagementOperations.Operation(SAVE, "Edit members", Access.CHANGE),
                    new ManagementOperations.Operation(REMOVE, "Remove members", Access.CHANGE),
                    new ManagementOperations.Operation(ADD, "Add members", Access.CHANGE),
                    new ManagementOperations.Operation(IMPORT, "Import members", Access.CHANGE),
                    new ManagementOperations.Operation(RESET_PASSWORD, "Reset member passwords", Access.CHANGE),
                    new ManagementOperations.Operation(ATTRIBUTES_IMPORT, "Import member permission attributes", Access.CHANGE),
                    new ManagementOperations.Operation(ATTRIBUTES_DEFINE, "Define derived member permission attributes", Access.CHANGE),
                    new ManagementOperations.Operation(API_KEY_REVOKE, "Revoke a member's API keys", Access.CHANGE, "member-api-keys"),
                    new ManagementOperations.Operation(API_KEYS_ISSUE_BATCH, "Issue API keys in bulk", Access.CHANGE, "member-api-keys"));
        }
    }

    public static record ResetPwd(String userId, String newPasswd) {}

    final UserSvc userSvc;
    final UserPermissionSvc userPermissionSvc;
    final AuthorizationPolicies authorizationPolicies;
    final PermissionAttributeSources attributeSources;
    @GetMapping("/getCur")
    public R<User> getCurUser() {
        return R.of(SystemUtils.getCurUser());
    }
    @GetMapping("/refreshCurUserPermission")
    public R<User> refreshCurUserPermission() {
        return R.of(userPermissionSvc.refreshCurUserPermission());
    }

    @Operation(summary = "Query role information by page")
    @ManagementEndpoint(Operations.READ)
    @PostMapping("/getUserInfoPage")
    public R<Page<UserInfo>> getUserInfoPage(HttpServletRequest request, HttpServletResponse response,
            @RequestBody PageCdt<String> cdt) {
    	User user = SystemUtils.getCurUser();
        Page<UserInfo> rs = userSvc.getUserInfoPage(cdt.getPageNum(), cdt.getPageSize(), cdt.getCdt(), user.getDomainId());
        return R.ok(rs);
    }

    @Operation(summary = "Save or update role information")
    @ManagementEndpoint(Operations.SAVE)
    @PostMapping("/saveOrUpdate")
    public R<UserDetail> saveOrUpdate(HttpServletRequest request, HttpServletResponse response,
            @RequestBody UserInfo userInfo) {
    	User user = SystemUtils.getCurUser();
    	userInfo.setDomainId(user.getDomainId());
        String id = userSvc.saveOrUpdate(userInfo);
        UserDetail userDetail = userSvc.getUserDetailByUserId(id, user.getDomainId());
        return R.ok(userDetail);
    }

    @ManagementEndpoint(Operations.REMOVE)
    @PostMapping("/deleteByIds")
    public R<Boolean> deleteByIds(HttpServletRequest request, HttpServletResponse response,
            @RequestBody Set<String> userIds) {
    	User user = SystemUtils.getCurUser();
        userSvc.deleteByIds(userIds, user.getDomainId());
        return R.ok(true);
    }

    @PostMapping("/resetUserPasswdByAdmin")
    @ManagementEndpoint(value = Operations.RESET_PASSWORD, systemAdministrator = true)
    public R<Boolean> resetUserPasswdByAdmin(HttpServletRequest request, HttpServletResponse response,
            @RequestBody ResetPwd rest) {
    	User user = SystemUtils.getCurUser();
        userSvc.resetUserPasswdByAdmin(rest.userId, rest.newPasswd, user.getDomainId());
        return R.ok(true);
    }

    @Operation(summary = "The signed-in member's own API Keys in the current domain, newest first")
    @GetMapping("/apiKeys")
    public R<List<UserSvc.ApiKeyView>> listOwnApiKeys() {
        User user = currentMember();
        return R.ok(userSvc.listApiKeys(user.getId(), user.getDomainId()));
    }

    public record CreateApiKey(String name) {}

    @Operation(summary = "Create an API Key for the signed-in member (the plaintext is returned only once)")
    @PostMapping("/apiKeys/create")
    public R<UserSvc.CreatedApiKey> createOwnApiKey(@RequestBody CreateApiKey body, HttpServletRequest httpRequest) {
        CredentialDelivery.requireInteractiveLogin(httpRequest);
        User user = currentMember();
        return R.ok(userSvc.createApiKey(user.getId(), user.getDomainId(), body.name()));
    }

    public record DeleteApiKey(String id) {}

    @Operation(summary = "Delete one of the signed-in member's own API Keys")
    @PostMapping("/apiKeys/delete")
    public R<Boolean> deleteOwnApiKey(@RequestBody DeleteApiKey body, HttpServletRequest httpRequest) {
        CredentialDelivery.requireInteractiveLogin(httpRequest);
        User user = currentMember();
        userSvc.deleteApiKey(user.getId(), user.getDomainId(), body.id());
        return R.ok(true);
    }

    /** API Keys belong to a domain membership, so a domain-less superAdmin has none. */
    private static User currentMember() {
        User user = SystemUtils.getCurUser();
        if (SystemUtils.isEmpty(user.getDomainId())) throw GovernanceRefusals.domainContextRequired();
        return user;
    }

    public record AddMember(String userId, Set<String> roleIds) {}

    @Operation(summary = "Batch create or update accounts by loginCode and join the current domain")
    @ManagementEndpoint(Operations.IMPORT)
    @PostMapping("/importUserBatch")
    public R<List<UserBatchResult>> importUserBatch(@RequestBody List<UserBatchItem> items) {
        return R.ok(userSvc.importUserBatch(items, SystemUtils.getCurUser().getDomainId()));
    }

    public record ApiKeyBatchRequest(List<String> userIds, boolean regenerate) {}

    @Operation(summary = "Batch issue one API Key, named as issued by an administrator, to explicit members (interactive login only); without regenerate only members holding no Key are issued, with regenerate each member's existing Keys are revoked first")
    @ManagementEndpoint(Operations.API_KEYS_ISSUE_BATCH)
    @PostMapping("/issueApiKeyBatch")
    public R<List<ApiKeyBatchResult>> issueApiKeyBatch(@RequestBody ApiKeyBatchRequest request, HttpServletRequest httpRequest) {
        CredentialDelivery.requireInteractiveLogin(httpRequest);
        boolean regenerate = request != null && request.regenerate();
        List<String> userIds = request == null ? null : request.userIds();
        return R.ok(userSvc.issueApiKeyBatch(userIds, regenerate, SystemUtils.getCurUser().getDomainId()));
    }

    public record GlobalUserEnabled(String userId, com.fasterxml.jackson.databind.JsonNode enabled) {}

    @Operation(summary = "Enable or disable a global account (superAdmin only; built-in accounts are protected)")
    @PostMapping("/setGlobalUserEnabled")
    public R<Boolean> setGlobalUserEnabled(@RequestBody GlobalUserEnabled request) {
        // The flag must be a real JSON boolean; a missing, null or mistyped value writes nothing.
        SystemUtils.assertTrue(request != null && request.enabled() != null && request.enabled().isBoolean(),
                "Parameter 'enabled' must not be empty");
        userSvc.setGlobalUserEnabled(request.userId(), request.enabled().asBoolean());
        return R.ok(true);
    }

    public record GlobalAccountSecurityTarget(String userId) {}
    public record GlobalAccountLifecycle(String userId, java.time.Instant expiresAt, Integer idleDays) {}
    public record GlobalSecurityAuditQuery(Long before, String beforeId, Integer limit) {}

    @Autowired(required = false)
    private io.ontomato.dataengine.service.SecurityAudit securityAudit;
    @Autowired(required = false)
    private io.ontomato.dataengine.service.SecurityAuditJobs securityAuditJobs;

    @Autowired
    private io.ontomato.dataengine.service.sys.impl.AccountLifecycle scopedLifecycle;

    public record DomainLifecycle(String id, java.time.Instant expiresAt, Integer idleDays) {}

    @ManagementEndpoint(Operations.SAVE)
    @PostMapping("/configureMemberLifecycle")
    public R<Boolean> configureMemberLifecycle(@RequestBody DomainLifecycle policy, HttpServletRequest request) {
        CredentialDelivery.requireInteractiveLogin(request);
        scopedLifecycle.configureMember(SystemUtils.getCurUser().getDomainId(), policy.id(), policy.expiresAt(), policy.idleDays());
        return R.ok(true);
    }

    @ManagementEndpoint(Operations.API_KEY_REVOKE)
    @PostMapping("/configureServiceKeyLifecycle")
    public R<Boolean> configureServiceKeyLifecycle(@RequestBody DomainLifecycle policy, HttpServletRequest request) {
        CredentialDelivery.requireInteractiveLogin(request);
        if (policy.idleDays() != null) {
            throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.BAD_REQUEST,
                    "Service keys use an explicit expiration date");
        }
        scopedLifecycle.configureServiceKey(SystemUtils.getCurUser().getDomainId(), policy.id(), policy.expiresAt());
        return R.ok(true);
    }

    @GetMapping("/securityAuditDailyReport")
    public R<io.ontomato.dataengine.service.SecurityAuditJobs.DailyReport> securityAuditDailyReport(
            @org.springframework.web.bind.annotation.RequestParam java.time.LocalDate day, HttpServletRequest request) {
        CredentialDelivery.requireInteractiveLogin(request);
        return R.ok(securityAuditJobs.readReport(day));
    }

    @PostMapping("/queryGlobalSecurityAudit")
    public R<List<io.ontomato.dataengine.bean.AuditLog>> queryGlobalSecurityAudit(
            @RequestBody GlobalSecurityAuditQuery body, HttpServletRequest request) {
        CredentialDelivery.requireInteractiveLogin(request);
        return R.ok(securityAudit.recentGlobalEvents(body.before(), body.beforeId(), body.limit()));
    }

    @PostMapping("/configureGlobalAccountLifecycle")
    public R<Boolean> configureGlobalAccountLifecycle(@RequestBody GlobalAccountLifecycle body, HttpServletRequest request) {
        return auditedGlobalAction(request, "account_lifecycle_update", body.userId(),
                () -> userSvc.configureGlobalAccountLifecycle(body.userId(), body.expiresAt(), body.idleDays()));
    }

    @PostMapping("/unlockGlobalAccount")
    public R<Boolean> unlockGlobalAccount(@RequestBody GlobalAccountSecurityTarget body, HttpServletRequest request) {
        return auditedGlobalAction(request, "account_unlock", body.userId(), () -> userSvc.unlockGlobalAccount(body.userId()));
    }

    @PostMapping("/revokeGlobalAccountSessions")
    public R<Boolean> revokeGlobalAccountSessions(@RequestBody GlobalAccountSecurityTarget body, HttpServletRequest request) {
        return auditedGlobalAction(request, "revoke_sessions", body.userId(), () -> userSvc.revokeGlobalAccountSessions(body.userId()));
    }

    private R<Boolean> auditedGlobalAction(HttpServletRequest request, String event, String target, Runnable action) {
        CredentialDelivery.requireInteractiveLogin(request);
        String actor = SystemUtils.getCurUserId();
        try {
            action.run();
        } catch (io.ontomato.dataengine.service.OwnerRefusal | org.springframework.web.server.ResponseStatusException refused) {
            if (securityAudit != null) securityAudit.record(request, event, false, actor, null, null);
            throw refused;
        }
        if (securityAudit != null) securityAudit.record(request, event, true, actor, null, target);
        return R.ok(true);
    }

    @ManagementEndpoint(Operations.ACCOUNT_LOOKUP)
    @PostMapping("/findAccount")
    public R<UserSvc.AccountSummary> findAccount(@RequestBody Map<String, String> body) {
        return R.ok(userSvc.findAccount(body.get("loginCode")));
    }

    @ManagementEndpoint(Operations.ADD)
    @PostMapping("/addMember")
    public R<UserDetail> addMember(@RequestBody AddMember body) {
        String domainId = SystemUtils.getCurUser().getDomainId();
        String id = userSvc.addMember(body.userId(), body.roleIds(), domainId);
        return R.ok(userSvc.getUserDetailByUserId(id, domainId));
    }

    public record GlobalAccountQuery(String keyword, Integer pageNum, Integer pageSize) {}

    @PostMapping("/searchGlobalAccounts")
    public R<Page<UserSvc.GlobalAccount>> searchGlobalAccounts(@RequestBody GlobalAccountQuery query) {
        return R.ok(userSvc.searchGlobalAccounts(query.keyword(), query.pageNum(), query.pageSize()));
    }

    @PostMapping("/deleteGlobalByIds")
    public R<Boolean> deleteGlobalByIds(@RequestBody Set<String> ids) {
        userSvc.deleteGlobalByIds(ids);
        return R.ok(true);
    }

    @Operation(summary = "Revoke every API Key the member holds in the current domain")
    @ManagementEndpoint(Operations.API_KEY_REVOKE)
    @PostMapping("/revokeApiKey")
    public R<Boolean> revokeApiKey(@RequestBody Map<String, String> body) {
        userSvc.revokeApiKeys(body.get("userId"), SystemUtils.getCurUser().getDomainId());
        return R.ok(true);
    }
    @ManagementEndpoint(Operations.ATTRIBUTES_READ)
    @GetMapping("/getPermissionAttributeNames")
    public R<PermissionAttributeCatalog> getPermissionAttributeCatalog() {
        User user = SystemUtils.getCurUser();
        return R.ok(userSvc.getPermissionAttributeCatalog(user.getDomainId()));
    }

    @ManagementEndpoint(Operations.ATTRIBUTES_IMPORT)
    @PostMapping("/importPermissionAttributes")
    public R<Integer> importPermissionAttributes(@RequestBody List<PermissionAttributeImport> items) {
        return R.ok(userSvc.importPermissionAttributes(items, SystemUtils.getCurUser().getDomainId()));
    }

    @ManagementEndpoint(Operations.ATTRIBUTES_READ)
    @GetMapping("/getPermissionAttributeSources")
    public R<List<PermissionAttributeSource>> getPermissionAttributeSources() {
        return R.ok(attributeSources.list(SystemUtils.getCurUser().getDomainId()));
    }

    /** Creates a derived user attribute, or replaces the definition with the same attribute name. */
    @ManagementEndpoint(Operations.ATTRIBUTES_DEFINE)
    @PostMapping("/savePermissionAttributeSource")
    public R<Boolean> savePermissionAttributeSource(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody PermissionAttributeSource source) {
        User user = SystemUtils.getCurUser();
        attributeSources.save(source, false, user.getDomainId(), user.getId(), GovernancePanelCopy.of(lang));
        return R.ok(true);
    }

    @ManagementEndpoint(Operations.ATTRIBUTES_DEFINE)
    @PostMapping("/deletePermissionAttributeSource")
    public R<Boolean> deletePermissionAttributeSource(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody Map<String, String> body) {
        User user = SystemUtils.getCurUser();
        attributeSources.delete(body.get("attrName"), user.getDomainId(), user.getId(), GovernancePanelCopy.of(lang));
        return R.ok(true);
    }
    @ManagementEndpoint(Operations.EFFECTIVE_PERMISSIONS_READ)
    @PostMapping("/getEffectivePermissions")
    public R<JSONObject> getEffectivePermissions(@RequestBody Map<String, String> body) {
        User user = SystemUtils.getCurUser();
        var userId = body.get("userId");
        var domainId = user.getDomainId();
        var result = JSONObject.from(userPermissionSvc.getEffectivePermissionView(userId, domainId));
        var grants = authorizationPolicies.subjectPolicyGrants(domainId, userId);
        result.put("managementOperations", grants.managementOperations());
        result.put("objectGrants", grants.objectGrants());
        return R.ok(result);
    }

}
