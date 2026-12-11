package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.applyDraftOrSubmitted;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.changedIds;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.csvCell;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.csvSafeCell;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.describe;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.field;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.inlineObjectArrayControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.jsonField;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.nonBlank;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.option;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.optionList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.panelOption;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.putText;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.record;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.recordQuery;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.ref;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.section;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.selectControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.stringList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.validationMessage;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysUser;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.sys.impl.ParameterizedRowPermissionSvc;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.ApiKeyBatchResult;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareSource;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;
import io.ontomato.dataengine.service.sys.bean.permission.RowPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.sys.bean.DerivedPermissionAttribute;
import io.ontomato.dataengine.service.sys.bean.UserInfo;
import io.ontomato.dataengine.util.EmailAddress;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.SubjectAttribution;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Supplier;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

/** Panel owner for {@code platform:User} (domain members, API Keys, and effective permissions). */
@Service
@RequiredArgsConstructor
public class UserGovernancePanelSvc {
    private static final String USER_TYPE = "platform:User";
    private static final String ROLE_TYPE = "platform:Role";
    private static final String ORG_UNIT_TYPE = "platform:OrgUnit";
    private static final Pattern UPPER = Pattern.compile("[A-Z]");
    private static final Pattern LOWER = Pattern.compile("[a-z]");
    private static final Pattern SPECIAL = Pattern.compile("[^A-Za-z0-9]");

    public enum MemberOperation {
        REMOVE("users.remove", false),
        REVOKE_API_KEY("users.revokeApiKey", true);

        private final String id;
        private final boolean apiKeyInspection;

        MemberOperation(String id, boolean apiKeyInspection) {
            this.id = id;
            this.apiKeyInspection = apiKeyInspection;
        }

        public String id() {
            return id;
        }

        private boolean inspectsApiKeys() {
            return apiKeyInspection;
        }

        private static MemberOperation find(String operation) {
            for (MemberOperation definition : values()) {
                if (definition.id.equals(operation)) return definition;
            }
            return null;
        }

        private static MemberOperation of(String operation) {
            var definition = find(operation);
            if (definition == null) throw new IllegalArgumentException("Unknown member operation: " + operation);
            return definition;
        }

        public static boolean supportsRowOperation(String operation) {
            var definition = find(operation);
            return definition != null;
        }
    }

    private final UserSvc userSvc;
    private final RoleSvc roleSvc;
    private final UserPermissionSvc userPermissionSvc;
    private final AuthorizationPolicies authorizationPolicies;
    private final RoleGovernancePanelSvc rolePanelSvc;
    private final SysUserDao userDao;
    private final SysRoleDao roleDao;
    private final SysDomainDao domainDao;
    private final SysDomainMembershipDao membershipDao;
    private final TransactionTemplate transactions;

    public long count(String domainId) {
        return membershipDao.countMembersWithAccount(domainId, true);
    }

    public JSONObject query(String domainId, String search, Integer pageNum, Integer pageSize, GovernancePanelCopy copy) {
        return queryResult(queryPage(domainId, search, pageNum, pageSize), copy);
    }

    public record MemberPage(List<UserInfo> members, long total) {}

    public MemberPage queryPage(String domainId, String search, Integer pageNum, Integer pageSize) {
        int safePage = pageNum != null && pageNum > 0 ? pageNum : 1;
        int safeSize = pageSize != null && pageSize > 0 ? Math.min(100, pageSize) : 20;
        String keyword = nonBlank(search);
        if (keyword == null) {
            Page<UserInfo> page = userSvc.getUserInfoPage(safePage, safeSize, null, domainId);
            return new MemberPage(page.getData(), page.getTotalRows());
        }

        // Match both userName and loginCode (the underlying getUserInfoPage filters userName only).
        Map<String, SysDomainMembership> members = membershipDao.queryList(
                CSysDomainMembership.builder().domainIdEqual(domainId).build()).stream()
                .collect(Collectors.toMap(SysDomainMembership::getUserId, m -> m, (a, b) -> a));
        if (members.isEmpty()) {
            return new MemberPage(List.of(), 0);
        }
        String needle = keyword.toLowerCase(Locale.ROOT);
        List<SysUser> matched = userDao.queryList(CSysUser.builder().active(1).ids(members.keySet()).build()).stream()
                .filter(u -> containsIgnoreCase(u.getUserName(), needle) || containsIgnoreCase(u.getLoginCode(), needle))
                .sorted(Comparator.comparing(SysUser::getLoginCode, Comparator.nullsLast(String::compareToIgnoreCase))
                        .thenComparing(SysUser::getId, Comparator.nullsLast(String::compareTo)))
                .toList();
        int from = Math.min((safePage - 1) * safeSize, matched.size());
        int to = Math.min(from + safeSize, matched.size());
        List<SysUser> slice = matched.subList(from, to);
        Set<String> sliceIds = slice.stream().map(SysUser::getId).collect(Collectors.toSet());
        Map<String, List<SysRole>> roles = sliceIds.isEmpty() ? Map.of() : roleSvc.getUserRoles(sliceIds, domainId);
        Map<String, Map<String, List<String>>> attrs = sliceIds.isEmpty() ? Map.of() : userSvc.getPermissionAttributes(sliceIds, domainId);
        Set<String> keyHolders = userSvc.apiKeyHolders(domainId, sliceIds);
        var page = slice.stream().map(user -> {
            UserInfo info = SystemUtils.copy(user, UserInfo.class);
            info.setLoginPasswd(null);
            info.setDomainId(domainId);
            SysDomainMembership membership = members.get(user.getId());
            info.setIsAdmin(membership.getIsAdmin());
            info.setHasApiKey(keyHolders.contains(user.getId()));
            info.setRoles(roles.getOrDefault(user.getId(), List.of()));
            info.setPermissionAttributes(attrs.getOrDefault(user.getId(), Map.of()));
            return info;
        }).toList();
        return new MemberPage(page, matched.size());
    }

    public JSONObject queryResult(MemberPage page, GovernancePanelCopy copy) {
        Map<String, String> labels = memberFieldLabels(copy, false);
        JSONArray rows = new JSONArray();
        for (UserInfo info : page.members()) rows.add(toRecord(info, labels, false, copy));
        return recordQuery(rows, page.total());
    }

    public record QueryWithOperationReasons(JSONObject value, Map<String, Map<String, String>> operationReasons) {}

    public QueryWithOperationReasons queryWithOperationReasons(MemberPage page, List<String> operations, GovernancePanelCopy copy) {
        Map<String, Map<String, String>> reasons = new LinkedHashMap<>();
        for (UserInfo info : page.members()) {
            Map<String, String> byOperation = new LinkedHashMap<>();
            for (String operation : operations) {
                byOperation.put(operation, operationRefusal(operation, copy,
                        () -> new MemberOperationFacts(info.getIsAdmin(), info.isHasApiKey())));
            }
            reasons.put(info.getId(), byOperation);
        }
        return new QueryWithOperationReasons(queryResult(page, copy), reasons);
    }

    public record OperationInspection(String name, String operation, List<String> ids) {}

    public JSONObject inspectOperations(String domainId, List<OperationInspection> inspections, GovernancePanelCopy copy) {
        var ids = inspections.stream()
                .flatMap(item -> item.ids().stream()).collect(Collectors.toSet());
        var memberships = membershipsById(domainId, ids);
        var keyHolders = ids.isEmpty() ? Set.<String>of() : userSvc.apiKeyHolders(domainId, ids);
        JSONObject result = new JSONObject();
        for (var item : inspections) {
            result.put(item.name(), item.ids().stream().map(id -> operationRefusal(item.operation(), copy, () -> {
                var member = requireMembership(memberships.get(id), copy);
                return new MemberOperationFacts(member.getIsAdmin(), keyHolders.contains(id));
            })).toList());
        }
        return result;
    }

    public static boolean inspectsApiKeys(OperationInspection inspection) {
        return inspectsApiKeys(inspection.operation());
    }

    public static boolean inspectsApiKeys(String operation) {
        return MemberOperation.of(operation).inspectsApiKeys();
    }

    private Map<String, SysDomainMembership> membershipsById(String domainId, Collection<String> ids) {
        if (ids.isEmpty()) return Map.of();
        return membershipDao.queryList(CSysDomainMembership.builder().domainIdEqual(domainId).userIds(ids).build()).stream()
                .collect(Collectors.toMap(SysDomainMembership::getUserId, member -> member));
    }

    public JSONObject record(String domainId, String userId, GovernancePanelCopy copy) {
        UserInfo info = requireMemberInfo(domainId, userId, copy);
        return toRecord(info, memberFieldLabels(copy, true), true, copy);
    }

    /** {@code viewerId} is the reader: derived values are shown only for source fields the reader may read in detail. */
    public JSONObject form(String domainId, String userId, JSONObject draft, String viewerId, GovernancePanelCopy copy) {
        boolean creating = userId == null || userId.isBlank();
        UserInfo existing = creating ? null : requireMemberInfo(domainId, userId, copy);
        boolean builtInAdmin = existing != null && isBuiltInAccount(existing.getId());
        JSONObject baseValues = creating ? defaultCreateValues() : existingFormValues(existing);
        JSONObject values = draft == null ? baseValues : applyDraftOrSubmitted(baseValues, draft, null);

        List<SysRole> domainRoles = domainRoles(domainId);
        JSONArray roleOptions = new JSONArray();
        for (SysRole role : domainRoles) {
            if (DomainMemberPolicy.isReservedRole(role)) continue;
            roleOptions.add(option(role.getId(), role.getRoleName(), nonBlank(role.getRoleDesc()), null));
        }

        JSONArray sections = JSONArray.of(
                section("account", copy.get("user.section.account.title"), null),
                section("domainAccess", copy.get("user.section.domain.title"), copy.get("user.section.domain.hint")));

        JSONArray fields = new JSONArray();
        fields.add(field(
                "/loginCode", copy.get("user.field.loginCode"), textControl(false, 100),
                PanelFormFields.stringSchema(100), true, builtInAdmin,
                builtInAdmin ? copy.get("user.readonly.builtinLoginCode") : null,
                null, null, null, "account", false));
        fields.add(field(
                "/userName", copy.get("user.field.userName"), textControl(false, 100),
                PanelFormFields.stringSchema(100), true, false, null,
                null, null, null, "account", false));
        if (creating) {
            fields.add(field(
                    "/loginPasswd", copy.get("user.field.loginPasswd"), JSONObject.of("kind", "text", "secret", true),
                    passwordSchema(), true, false, null,
                    copy.get("user.field.loginPasswd.help"), null, null, "account", false));
        }
        fields.add(field(
                "/mobileNumber", copy.get("user.field.mobileNumber"), textControl(false, 50),
                PanelFormFields.stringSchema(50), false, false, null,
                null, null, null, "account", false));
        fields.add(field(
                "/email", copy.get("user.field.email"), textControl(false, 120),
                PanelFormFields.stringSchema(120), false, false, null,
                null, null, null, "account", false));
        fields.add(field(
                "/imsAdress", copy.get("user.field.imsAdress"), textControl(false, 120),
                PanelFormFields.stringSchema(120), false, false, null,
                null, null, null, "account", false));
        fields.add(field(
                "/notes", copy.get("user.field.notes"), textControl(true, 500),
                PanelFormFields.stringSchema(500), false, false, null,
                null, null, null, "account", false));
        fields.add(field(
                "/roleIds", copy.get("user.field.roleIds"), selectControl(roleOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")), false, false, null,
                null, null, null, "domainAccess", false));

        JSONArray attrItemFields = JSONArray.of(
                field("/name", copy.get("user.field.permissionAttributes.name"), textControl(false, 100),
                        PanelFormFields.stringSchema(100), true, false, null, null, null, null, null, false),
                field("/values", copy.get("user.field.permissionAttributes.values"), selectControl(new JSONArray(), true, true),
                        PanelFormFields.arraySchema(PanelFormFields.schema("string")), false, false, null, null, null, null, null, false));
        JSONObject attrItemSchema = JSONObject.of(
                "type", "object",
                "properties", JSONObject.of(
                        "name", PanelFormFields.stringSchema(100),
                        "values", PanelFormFields.arraySchema(PanelFormFields.schema("string"))),
                "required", JSONArray.of("name"));
        JSONObject attrControl = inlineObjectArrayControl(
                copy.get("user.field.permissionAttributes.add"),
                copy.get("user.field.permissionAttributes.empty"),
                JSONObject.of("name", "", "values", new JSONArray()));
        attrControl.put("itemFields", attrItemFields);
        attrControl.put("itemKeyPath", "/name");
        fields.add(field(
                "/permissionAttributes", copy.get("user.field.permissionAttributes"),
                attrControl,
                PanelFormFields.arraySchema(attrItemSchema), false, false, null,
                null, null, null, "domainAccess", false));

        List<DerivedPermissionAttribute> derived = creating
                ? List.of() : derivedAttributes(existing.getId(), domainId, viewerId);
        if (!derived.isEmpty()) {
            fields.add(derivedAttributesField(copy));
            values.put("derivedAttributes", derivedAttributeEntries(derived, copy));
        }

        List<ObjectNode> errors = draft == null
                ? List.of()
                : validateForm(domainId, existing, values, creating, domainRoles, copy);

        values.remove("loginPasswd");
        JSONObject bodySchema = buildBodySchema(creating);
        return describe(
                fields, sections, values, errors,
                "/panel/governance/users/save",
                bodySchema);
    }

    public JSONObject save(String domainId, JSONObject request, GovernancePanelCopy copy) {
        String id = nonBlank(request.getString("id"));
        boolean creating = id == null;
        UserInfo existing = creating ? null : requireMemberInfo(domainId, id, copy);
        List<String> submittedFields = stringList(request.get("submittedFields"));
        JSONObject baseValues = creating ? defaultCreateValues() : existingFormValues(existing);
        JSONObject merged = applyDraftOrSubmitted(baseValues, request, submittedFields.isEmpty() ? null : submittedFields);

        List<SysRole> domainRoles = domainRoles(domainId);
        List<ObjectNode> errors = validateForm(domainId, existing, merged, creating, domainRoles, copy);
        if (!errors.isEmpty()) {
            throw new GovernancePanelRefusal(
                    "USER_INVALID_INPUT",
                    validationMessage(errors, copy.get("user.error.invalidForm")),
                    errors);
        }

        String loginCode = merged.getString("loginCode").trim();
        if (!creating && isBuiltInAccount(existing.getId()) && !Objects.equals(existing.getLoginCode(), loginCode)) {
            throw new GovernancePanelRefusal(
                    "USER_BUILTIN_LOGIN_CODE_PROTECTED",
                    copy.get("user.readonly.builtinLoginCode"),
                    List.of(fieldError("/loginCode", "invalid_option", copy.get("user.readonly.builtinLoginCode"))));
        }

        UserInfo toSave = new UserInfo();
        toSave.setId(creating ? null : existing.getId());
        toSave.setDomainId(domainId);
        toSave.setLoginCode(loginCode);
        toSave.setUserName(merged.getString("userName").trim());
        // An optional field left blank is stored as "": the account update skips null columns, so null would keep the old value.
        toSave.setMobileNumber(optionalText(merged, "mobileNumber"));
        toSave.setEmail(optionalText(merged, "email"));
        toSave.setImsAdress(optionalText(merged, "imsAdress"));
        toSave.setNotes(optionalText(merged, "notes"));
        if (creating) {
            toSave.setLoginPasswd(UserEncryptUtil.encrypt(merged.getString("loginPasswd")));
        }

        List<String> selectedRoleIds = stringList(merged.get("roleIds"));
        Map<String, SysRole> roleById = domainRoles.stream().collect(Collectors.toMap(SysRole::getId, r -> r));
        List<SysRole> roles = selectedRoleIds.stream().map(roleById::get).filter(Objects::nonNull).toList();
        toSave.setRoles(roles);
        toSave.setPermissionAttributes(parsePermissionAttributesMap(merged.get("permissionAttributes")));

        String savedId;
        try {
            savedId = transactions.execute(status -> userSvc.saveOrUpdate(toSave));
        } catch (ServiceException e) {
            if (e.getMessage() != null && e.getMessage().contains("Account already exists")) {
                String msg = copy.get("user.error.loginCodeExists");
                throw new GovernancePanelRefusal(
                        "USER_INVALID_INPUT",
                        msg,
                        List.of(fieldError("/loginCode", "already_exists", msg)));
            }
            throw e;
        }
        // The roles the user joined or left: their member counts and members change with the save.
        return JSONObject.of("id", savedId, "changedRoleIds",
                changedIds(stringList(baseValues.get("roleIds")), roles.stream().map(SysRole::getId).toList()));
    }

    private static String deleteRefusalReason(Integer isAdmin, GovernancePanelCopy copy) {
        return Objects.equals(1, isAdmin) ? copy.get("user.unavailable.builtinAdminRemove") : null;
    }

    public JSONObject delete(String domainId, String userId, GovernancePanelCopy copy) {
        SysDomainMembership member = requireMembership(domainId, userId, copy);
        String reason = deleteRefusalReason(member.getIsAdmin(), copy);
        if (reason != null) {
            throw new GovernancePanelRefusal("USER_BUILTIN_ADMIN_PROTECTED", reason);
        }
        userSvc.deleteByIds(Set.of(userId), domainId);
        return JSONObject.of("id", userId);
    }

    public JSONObject resetPassword(String domainId, String userId, String newPassword, GovernancePanelCopy copy) {
        requireMembership(domainId, userId, copy);
        if (newPassword == null || newPassword.isBlank()) {
            throw new GovernancePanelRefusal(
                    "USER_PASSWORD_INVALID",
                    copy.get("user.error.passwordRequired"),
                    List.of(fieldError("/newPassword", "required", copy.get("user.error.passwordRequired"))));
        }
        if (!isStrongPassword(newPassword)) {
            throw new GovernancePanelRefusal(
                    "USER_PASSWORD_WEAK",
                    copy.get("user.error.passwordWeak"),
                    List.of(fieldError("/newPassword", "invalid_format", copy.get("user.error.passwordWeak"))));
        }
        userSvc.resetUserPasswdByAdmin(userId, UserEncryptUtil.encrypt(newPassword), domainId);
        return JSONObject.of("id", userId);
    }

    public JSONObject lookupAccount(String domainId, String keyword, GovernancePanelCopy copy) {
        String code = nonBlank(keyword);
        JSONArray options = new JSONArray();
        JSONArray diagnostics = new JSONArray();
        if (code != null) {
            UserSvc.AccountSummary account = userSvc.findAccount(code);
            if (account != null) {
                boolean alreadyMember = findMembership(domainId, account.id()) != null;
                String unavailable = alreadyMember ? copy.get("user.error.alreadyMember") : null;
                options.add(panelOption(
                        account.id(),
                        account.id(),
                        account.userName() == null || account.userName().isBlank() ? account.loginCode() : account.userName(),
                        account.loginCode(),
                        unavailable));
                if (unavailable != null) {
                    diagnostics.add(unavailable);
                }
            } else {
                diagnostics.add(copy.get("user.error.accountNotFound"));
            }
        }
        JSONObject result = optionList(options, options.size());
        if (!diagnostics.isEmpty()) {
            result.put("diagnostics", diagnostics);
        }
        return result;
    }

    public JSONObject addToDomain(String domainId, String userId, String loginCode, Collection<String> roleIds, GovernancePanelCopy copy) {
        String targetId = nonBlank(userId);
        if (targetId == null && nonBlank(loginCode) != null) {
            UserSvc.AccountSummary account = userSvc.findAccount(nonBlank(loginCode));
            if (account != null) targetId = account.id();
        }
        SysUser user = targetId == null ? null : userDao.getById(targetId);
        if (user == null || !Objects.equals(1, user.getActive()) || SystemUtils.SUPER_ADMIN.equals(user.getId())) {
            throw new GovernancePanelRefusal("USER_ACCOUNT_NOT_FOUND", copy.get("user.error.accountNotFound"));
        }
        if (findMembership(domainId, targetId) != null) {
            throw new GovernancePanelRefusal("USER_ALREADY_DOMAIN_MEMBER", copy.get("user.error.alreadyMember"));
        }
        Set<String> selected = roleIds == null ? Set.of() : new LinkedHashSet<>(roleIds);
        Set<String> validRoleIds = domainRoles(domainId).stream().map(SysRole::getId).collect(Collectors.toSet());
        if (!validRoleIds.containsAll(selected)) {
            throw new GovernancePanelRefusal(
                    "USER_ROLE_INVALID",
                    copy.get("user.error.roleInvalid"),
                    List.of(fieldError("/roleIds", "invalid_option", copy.get("user.error.roleInvalid"))));
        }
        String addedId = userSvc.addMember(targetId, selected, domainId);
        return JSONObject.of("id", addedId);
    }

    public JSONObject effectivePermissions(String domainId, String userId, GovernancePanelCopy copy) {
        UserInfo member = requireMemberInfo(domainId, userId, copy);
        EffectivePermissionView view = userPermissionSvc.getEffectivePermissionView(userId, domainId);
        var grants = authorizationPolicies.subjectPolicyGrants(domainId, userId);
        Set<String> detailEntries = rolePanelSvc == null ? Set.of() : rolePanelSvc.detailEntryIds(domainId);
        var entries = grants.objectGrants().stream()
                .filter(grant -> grant.target().kind() == Kind.ENTRY && !detailEntries.contains(grant.target().id()))
                .map(grant -> grant.target().id()).distinct().sorted().toList();
        var objects = grants.objectGrants().stream().filter(grant -> grant.target().kind() != Kind.ENTRY)
                .map(grant -> {
                    String label = ObjectPermissionVocabulary.kindLabel(grant.target().kind(), copy)
                            + " · " + ObjectPermissionVocabulary.verbLabel(grant.verb(), copy);
                    if (!grant.target().id().isEmpty()) label += " · " + grant.target().id();
                    if (grant.scope() != null) label += " · " + ObjectPermissionVocabulary.scopeLabel(grant.scope(), copy);
                    return label;
                })
                .distinct().sorted().toList();

        Map<String, String> roleNames = view.effectiveRoles().stream()
                .collect(Collectors.toMap(SysRole::getId, role -> DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy)));
        JSONObject fields = new JSONObject();
        fields.put("directRoles", view.directRoles().stream().map(role -> roleReference(role, copy)).toList());
        fields.put("organizationRoleGrants", view.organizationRoleGrants().stream()
                .map(grant -> roleNames.get(grant.roleId()) + " — "
                        + recipientLabel(view, grant.grantType(), grant.sourceId(), copy)).toList());
        fields.put("effectiveRoles", view.effectiveRoles().stream().map(role -> roleReference(role, copy)).toList());
        fields.put("organizationPaths", view.organizationPaths().values().stream().map(path -> String.join(" / ", path)).toList());
        fields.put("positionPaths", view.positionPaths().values().stream().map(path -> String.join(" / ", path)).toList());
        fields.put("entryPermissions", entries);
        fields.put("objectPermissions", objects);
        fields.put("directRoleCount", view.directRoles().size());
        fields.put("orgRoleGrantCount", view.organizationRoleGrants().size());
        fields.put("effectiveRoleCount", view.effectiveRoles().size());
        fields.put("entryPermissionCount", entries.size());
        fields.put("managementGroupCount", grants.managementGroups().size());
        fields.put("orgShareCount", view.organizationShares().size());
        fields.put("subjectDataFullAccess", view.subjectDataPermission().isFullData());
        fields.put("managedOrgDataFullAccess", view.managedOrganizationDataPermission().isFullData());
        fields.put("effectiveDataFullAccess", view.effectiveDataPermission().isFullData());
        fields.put("sourceExplanation", copy.get("user.effective.source"));
        return effectiveRecord(userId, USER_TYPE,
                nonBlank(member.getUserName()) == null ? member.getLoginCode() : member.getUserName(),
                member.getLoginCode(), fields, copy);
    }

    /**
     * Every organization grant reaching the member, once each: whom it is given to, the roles it brings and whose
     * data it shares, and the organization that gives it, where it is edited (a reference the page can open).
     */
    public List<JSONObject> effectiveGrantSources(String domainId, String userId, GovernancePanelCopy copy) {
        EffectivePermissionView view = requireEffectivePermissions(domainId, userId, copy);
        Map<String, SysRole> rolesById = view.effectiveRoles().stream()
                .collect(Collectors.toMap(SysRole::getId, role -> role, (left, right) -> left));
        Map<String, JSONObject> sources = new LinkedHashMap<>();
        for (var grant : view.organizationRoleGrants()) {
            JSONObject fields = grantSource(sources, view, grant.grantType(), grant.sourceId(), grant.orgId(), copy);
            SysRole role = rolesById.get(grant.roleId());
            if (role != null) fields.getJSONArray("roles").add(roleReference(role, copy));
        }
        for (var source : view.organizationShares()) {
            var share = source.share();
            JSONObject fields = grantSource(sources, view, share.grantType(), share.sourceId(), share.orgId(), copy);
            fields.getJSONArray("shares").add(copy.format("org.grant.labelCount",
                    Map.of("label", shareScopeLabel(view, share, true, copy), "count", source.coveredUsers())));
        }
        return sources.entrySet().stream().map(entry -> {
            JSONObject fields = entry.getValue();
            return effectiveRecord(entry.getKey(), null, fields.getString("source"),
                    fields.getJSONObject("organization").getString("label"), fields, copy);
        }).toList();
    }

    private static JSONObject grantSource(Map<String, JSONObject> sources, EffectivePermissionView view,
            String grantType, String sourceId, String orgId, GovernancePanelCopy copy) {
        return sources.computeIfAbsent(grantType + ":" + sourceId, key -> JSONObject.of(
                "source", recipientLabel(view, grantType, sourceId, copy),
                "organization", ref(ORG_UNIT_TYPE, orgId, path(view.organizationPaths(), orgId)),
                "roles", new JSONArray(),
                "shares", new JSONArray()));
    }

    public List<JSONObject> effectiveOrgShares(String domainId, String userId, GovernancePanelCopy copy) {
        EffectivePermissionView view = requireEffectivePermissions(domainId, userId, copy);
        return view.organizationShares().stream().map(source -> {
            var share = source.share();
            String scope = shareScopeLabel(view, share, false, copy);
            String recipient = recipientLabel(view, share.grantType(), share.sourceId(), copy);
            var contributions = source.roles().stream()
                    .map(role -> describeShareContribution(role, copy)).toList();
            JSONObject fields = JSONObject.of(
                    "sourceOrganization", path(view.organizationPaths(), share.orgId()),
                    "recipient", recipient,
                    "shareScope", scope,
                    "coveredOrganizations", source.organizationIds().stream()
                            .map(id -> path(view.organizationPaths(), id)).toList(),
                    "coveredUsers", source.coveredUsers(),
                    "roleContributions", contributions);
            if (share.scopeType().startsWith("self_")) {
                fields.put("shareBase", path(view.organizationPaths(), share.targetId()));
            }
            String key = share.grantType() + ":" + share.sourceId() + ":" + share.scopeType()
                    + ":" + share.targetId() + ":" + share.userId();
            return effectiveRecord(key, null, scope, recipient, fields, copy);
        }).toList();
    }

    // -------------------------------------------------------------------------
    // Effective access: delegates to the shared role-set summary in RoleGovernancePanelSvc
    // -------------------------------------------------------------------------

    /**
     * Effective permissions held by this member across the five governance categories (optionally filtered by category),
     * combining direct roles, organization-derived roles, domain-wide grants, authored objects, platform builtins, and
     * organization data shares.
     */
    public JSONArray effectiveAccess(
            SubjectContext viewer, String userId, String category, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        String domainId = viewer.identity().domainId();
        UserInfo member = requireMemberInfo(domainId, userId, copy);
        EffectivePermissionView view = userPermissionSvc.getEffectivePermissionView(userId, domainId);
        SubjectAttribution attribution = authorizationPolicies.subjectAttribution(domainId, userId);
        Map<String, SysRole> rolesById = rolesById(domainId, view, attribution);
        return rolePanelSvc.summarizeAccess(
                viewer, rolesById, attribution, view.effectiveDataPermission(), category, workbenchCatalog,
                userId, member.getLoginCode(), copy);
    }

    /** Category row counts for this member's effective-permissions filter dropdown. */
    public JSONObject effectiveAccessCounts(String domainId, String userId, GovernancePanelCopy copy) {
        return effectiveAccessCounts(domainId, userId, null, copy);
    }

    public JSONObject effectiveAccessCounts(
            String domainId, String userId, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        UserInfo member = requireMemberInfo(domainId, userId, copy);
        EffectivePermissionView view = userPermissionSvc.getEffectivePermissionView(userId, domainId);
        SubjectAttribution attribution = authorizationPolicies.subjectAttribution(domainId, userId);
        Map<String, SysRole> rolesById = rolesById(domainId, view, attribution);
        String label = nonBlank(member.getUserName()) == null ? member.getLoginCode() : member.getUserName();
        return rolePanelSvc.summarizeAccessCounts(
                userId, USER_TYPE, label, domainId, rolesById, attribution, view.effectiveDataPermission(),
                userId, member.getLoginCode(), workbenchCatalog, copy);
    }

    /**
     * The roles that reach this member: the ones the view counts, plus every role a policy arrives through — the
     * member role carries the domain's default policy and is not part of the view's own role list.
     */
    private Map<String, SysRole> rolesById(String domainId, EffectivePermissionView view, SubjectAttribution attribution) {
        Set<String> roleIds = new LinkedHashSet<>();
        view.effectiveRoles().forEach(role -> roleIds.add(role.getId()));
        attribution.policies().forEach(policy -> roleIds.addAll(policy.roleIds()));
        if (roleIds.isEmpty()) return Map.of();
        Map<String, SysRole> roles = new LinkedHashMap<>();
        roleDao.getByIds(roleIds).stream()
                .filter(role -> Objects.equals(domainId, role.getDomainId()))
                .forEach(role -> roles.put(role.getId(), role));
        return roles;
    }

    public List<JSONObject> effectiveManagementGroups(String domainId, String userId, GovernancePanelCopy copy) {
        requireMemberInfo(domainId, userId, copy);
        var groupsById = authorizationPolicies.managementGroups().stream()
                .collect(Collectors.toMap(
                        io.ontomato.dataengine.service.authorization.ManagementOperations.Group::groupId,
                        group -> group));
        return authorizationPolicies.subjectPolicyGrants(domainId, userId).managementGroups().stream()
                .filter(grant -> groupsById.containsKey(grant.groupId()))
                .map(grant -> {
                    var group = groupsById.get(grant.groupId());
                    String name = PermissionPolicyObjectForm.managementGroupLabel(group.groupId(), copy);
                    String access = PermissionPolicyObjectForm.managementGroupAccessLabel(group, grant.access(), copy);
                    return effectiveRecord(group.groupId(), null, name, group.groupId(),
                            JSONObject.of(
                                    "id", group.groupId(),
                                    "name", name,
                                    "access", access,
                                    "operationCount", group.operationCount()),
                            copy);
                })
                .toList();
    }

    public List<JSONObject> effectiveDataPermissions(String domainId, String userId, String scope, GovernancePanelCopy copy) {
        EffectivePermissionView view = requireEffectivePermissions(domainId, userId, copy);
        UserDataPermission permission = switch (Objects.toString(scope, "")) {
            case "subject" -> view.subjectDataPermission();
            case "managed" -> view.managedOrganizationDataPermission();
            case "effective" -> view.effectiveDataPermission();
            default -> throw new GovernancePanelRefusal("USER_INVALID_TARGET", copy.get("user.effective.invalidScope"));
        };

        String explanation = copy.get("user.effective.explanation." + scope);
        if (permission.isFullData()) {
            String all = copy.get("user.effective.allClasses");
            return List.of(effectiveRecord("*", null, all, null, JSONObject.of(
                    "className", "*", "classLabel", all, "fullData", true, "scopeExplanation", explanation,
                    "rowScopeSummary", copy.get("user.effective.allRows"),
                    "columnScopeSummary", copy.get("user.effective.allColumns")), copy));
        }

        Set<String> classNames = RoleGovernancePanelSvc.dataClassNames(permission);
        if (classNames.isEmpty()) {
            return List.of();
        }
        Map<String, JSONObject> definitions = rolePanelSvc.classDefinitions(domainId);
        return classNames.stream()
                .map(name -> dataPermissionRecord(name, permission, definitions.get(name), explanation, copy)).toList();
    }

    private static JSONObject dataPermissionRecord(
            String name, UserDataPermission permission, JSONObject definition, String explanation, GovernancePanelCopy copy) {
        RoleGovernancePanelSvc.DataClass data = RoleGovernancePanelSvc.dataClass(name, permission, definition, copy);
        JSONObject fields = JSONObject.of("className", name, "classLabel", data.label(), "fullData", false,
                "scopeExplanation", explanation, "rowScopeSummary", data.rowSummary(), "rowFilter", data.filters(),
                "columnScopeSummary", data.columnSummary(), "columnDetails", data.columnDetails());
        if (data.metadataMissing()) fields.put("coverage", copy.get("user.effective.classMetadataMissing"));
        return effectiveRecord(name, null, data.label(), null, fields, copy);
    }

    private EffectivePermissionView requireEffectivePermissions(String domainId, String userId, GovernancePanelCopy copy) {
        requireMembership(domainId, userId, copy);
        return userPermissionSvc.getEffectivePermissionView(userId, domainId);
    }

    private static JSONObject effectiveRecord(String key, String type, String label, String subtitle,
            JSONObject fields, GovernancePanelCopy copy) {
        Map<String, String> labels = new LinkedHashMap<>();
        fields.keySet().forEach(field -> labels.put(field, copy.get("user.effective.field." + field)));
        return GovernancePanelFormHelper.record(key, type, label, subtitle, fields, labels, null, null);
    }

    private static JSONObject roleReference(SysRole role, GovernancePanelCopy copy) {
        return ref(ROLE_TYPE, role.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy));
    }

    private static String path(Map<String, List<String>> paths, String id) {
        return String.join(" / ", paths.get(id));
    }

    private static String recipientLabel(EffectivePermissionView view, String type, String source, GovernancePanelCopy copy) {
        String name = "position".equals(type) ? path(view.positionPaths(), source) : path(view.organizationPaths(), source);
        return copy.format("org.grant.recipient." + type, Map.of("name", name));
    }

    /**
     * A shared scope in the organization grants' own words. A relative scope is reported at the organization it is
     * counted from; {@code atBase} names that organization in the label instead of leaving it to a base column.
     */
    private static String shareScopeLabel(
            EffectivePermissionView view, OrganizationShareView share, boolean atBase, GovernancePanelCopy copy) {
        String type = share.scopeType();
        return switch (type) {
            case "organization", "subtree" -> copy.format("org.grant.target." + type,
                    Map.of("name", path(view.organizationPaths(), share.targetId())));
            case "position" -> copy.format("org.grant.target.position",
                    Map.of("name", path(view.positionPaths(), share.targetId())));
            case "member" -> {
                UserSvc.AccountSummary account = view.memberAccounts().get(share.userId());
                String accountLabel = nonBlank(account.userName()) == null ? account.loginCode()
                        : account.userName() + " (" + account.loginCode() + ")";
                yield copy.format("org.grant.target.member",
                        Map.of("name", path(view.organizationPaths(), share.targetId()) + " / " + accountLabel));
            }
            case "self_organization", "self_descendants", "self_subtree" -> atBase
                    ? copy.format("org.grant.relative." + type + ".at",
                            Map.of("name", view.organizationPaths().get(share.targetId()).getLast()))
                    : copy.get("org.grant.relative." + type);
            default -> throw new IllegalStateException("Unknown organization share scope: " + type);
        };
    }

    private static String describeShareContribution(OrganizationShareSource.RoleContribution role, GovernancePanelCopy copy) {
        String name = nonBlank(role.roleName()) == null ? role.roleId() : role.roleName();
        List<String> parts = new ArrayList<>();
        for (String className : role.rows().getFullRowPermissions().stream().sorted().toList()) {
            String label = "*".equals(className) ? copy.get("user.effective.allClasses") : className;
            parts.add(label + " — " + copy.get("user.effective.allRows"));
        }
        for (RowPermission row : role.rows().getRowPermissions()) {
            parts.add(row.getClassName() + " — " + row.getCustomMqlFragment());
        }
        String contributors = copy.format("user.effective.contributors", Map.of("n", role.contributors()));
        String rows = parts.isEmpty() ? copy.get("user.effective.noRules") : String.join(" · ", parts);
        return name + " (" + contributors + ") — " + rows;
    }

    private record MemberOperationFacts(Integer isAdmin, boolean hasKey) {}

    private static String operationRefusal(String operation, GovernancePanelCopy copy, Supplier<MemberOperationFacts> facts) {
        var definition = MemberOperation.of(operation);
        var fact = facts.get();
        return switch (definition) {
            case REMOVE -> deleteRefusalReason(fact.isAdmin(), copy);
            case REVOKE_API_KEY -> fact.hasKey() ? null : copy.get("user.unavailable.apiKeyMissing");
        };
    }

    public JSONObject revokeApiKey(String domainId, String userId, GovernancePanelCopy copy) {
        requireMembership(domainId, userId, copy);
        if (!userSvc.apiKeyHolders(domainId, Set.of(userId)).contains(userId)) {
            throw new GovernancePanelRefusal("USER_API_KEY_NOT_FOUND", copy.get("user.unavailable.apiKeyMissing"));
        }
        userSvc.revokeApiKeys(userId, domainId);
        return JSONObject.of("id", userId);
    }

    public JSONObject inspectApiKeyBatch(String domainId, String scope, List<String> requestedUserIds, boolean regenerate, GovernancePanelCopy copy) {
        List<SysDomainMembership> targets = resolveApiKeyBatchTargets(domainId, scope, requestedUserIds, copy);
        long existingKeyCount = userSvc.apiKeyHolders(domainId,
                targets.stream().map(SysDomainMembership::getUserId).toList()).size();
        long overwriteCount = regenerate ? existingKeyCount : 0;
        long issueCount = regenerate ? targets.size() : (targets.size() - existingKeyCount);
        return JSONObject.of(
                "targetCount", targets.size(),
                "existingKeyCount", existingKeyCount,
                "overwriteCount", overwriteCount,
                "issueCount", issueCount);
    }

    public JSONObject issueApiKeyBatch(String domainId, String scope, List<String> requestedUserIds, boolean regenerate, GovernancePanelCopy copy) {
        List<SysDomainMembership> targets = resolveApiKeyBatchTargets(domainId, scope, requestedUserIds, copy);
        List<String> targetIds = targets.stream().map(SysDomainMembership::getUserId).toList();

        List<ApiKeyBatchResult> results = userSvc.issueApiKeyBatch(targetIds, regenerate, domainId);
        Map<String, SysUser> usersById = userDao.getByIds(new LinkedHashSet<>(targetIds)).stream()
                .collect(Collectors.toMap(SysUser::getId, u -> u, (a, b) -> a));
        SysDomain domain = domainDao.getById(domainId);
        String domainName = domain == null || domain.getName() == null ? domainId : domain.getName();

        List<String> issuedUserIds = new ArrayList<>();
        StringBuilder csv = new StringBuilder();
        csv.append('\uFEFF');
        csv.append(String.join(",",
                csvCell(copy.get("user.csv.domain")),
                csvCell(copy.get("user.csv.loginCode")),
                csvCell(copy.get("user.csv.userName")),
                csvCell(copy.get("user.csv.status")),
                csvCell(copy.get("user.csv.apiKey")))).append("\r\n");

        for (ApiKeyBatchResult item : results) {
            if (item.issued()) issuedUserIds.add(item.userId());
            SysUser user = usersById.get(item.userId());
            String userName = user == null || user.getUserName() == null ? "" : user.getUserName();
            String loginCode = item.loginCode() == null ? "" : item.loginCode();
            String rawApiKey = item.issued() ? item.apiKey() : "";
            String statusLabel = item.issued() ? copy.get("user.csv.issued") : copy.get("user.csv.skipped");
            csv.append(String.join(",",
                    csvSafeCell(domainName),
                    csvSafeCell(loginCode),
                    csvSafeCell(userName),
                    csvSafeCell(statusLabel),
                    csvCell(rawApiKey))).append("\r\n");
        }

        String safeDomain = domainName.replaceAll("[^A-Za-z0-9._-]+", "_");
        return JSONObject.of(
                "issuedCount", issuedUserIds.size(),
                "skippedCount", results.size() - issuedUserIds.size(),
                "issuedUserIds", issuedUserIds,
                "csv", JSONObject.of(
                        "filename", "api-keys-" + safeDomain + ".csv",
                        "contentType", "text/csv;charset=utf-8",
                        "content", csv.toString()));
    }

    private List<SysDomainMembership> resolveApiKeyBatchTargets(
            String domainId, String scope, List<String> requestedUserIds, GovernancePanelCopy copy) {
        List<SysDomainMembership> domainMembers = membershipDao.queryList(
                CSysDomainMembership.builder().domainIdEqual(domainId).build());
        Map<String, SysDomainMembership> membershipByUser = domainMembers.stream()
                .collect(Collectors.toMap(SysDomainMembership::getUserId, m -> m, (a, b) -> a));
        boolean allScope = "all".equalsIgnoreCase(nonBlank(scope));
        List<SysDomainMembership> targets;
        if (allScope) {
            targets = domainMembers;
        } else {
            List<String> ids = requestedUserIds == null ? List.of() : requestedUserIds.stream()
                    .filter(Objects::nonNull)
                    .map(String::trim)
                    .filter(id -> !id.isEmpty())
                    .distinct()
                    .toList();
            targets = ids.stream()
                    .map(membershipByUser::get)
                    .filter(Objects::nonNull)
                    .toList();
        }
        if (targets.isEmpty()) {
            throw new GovernancePanelRefusal("USER_API_KEY_BATCH_EMPTY", copy.get("user.error.apiKeyBatchEmpty"));
        }
        return targets;
    }

    private JSONObject toRecord(UserInfo info, Map<String, String> labels, boolean detail, GovernancePanelCopy copy) {
        JSONObject fields = new JSONObject();
        putText(fields, "loginCode", info.getLoginCode());
        putText(fields, "userName", info.getUserName());
        putText(fields, "mobileNumber", info.getMobileNumber());
        putText(fields, "email", info.getEmail());
        putText(fields, "imsAdress", info.getImsAdress());
        putText(fields, "notes", info.getNotes());

        JSONArray roleRefs = new JSONArray();
        if (info.getRoles() != null) {
            for (SysRole role : info.getRoles()) {
                roleRefs.add(roleReference(role, copy));
            }
        }
        fields.put("roles", roleRefs);
        fields.put("isBuiltInAccount", Objects.equals(1, info.getIsAdmin()));
        fields.put("hasApiKey", info.isHasApiKey());
        fields.put("apiKeyStatus", info.isHasApiKey() ? copy.get("user.apiKey.issued") : copy.get("user.apiKey.notIssued"));
        if (detail) {
            fields.put("permissionAttributes", jsonField(toAttributeEntries(info.getPermissionAttributes())));
        }

        Map<String, String> tones = new LinkedHashMap<>();
        tones.put("apiKeyStatus", info.isHasApiKey() ? "success" : "default");

        String label = nonBlank(info.getUserName()) != null ? info.getUserName() : info.getLoginCode();
        return GovernancePanelFormHelper.record(info.getId(), USER_TYPE, label, info.getLoginCode(), fields, labels, tones, null);
    }

    private Map<String, String> memberFieldLabels(GovernancePanelCopy copy, boolean detail) {
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("loginCode", copy.get("user.field.loginCode"));
        labels.put("userName", copy.get("user.field.userName"));
        labels.put("roles", copy.get("user.field.roleIds"));
        labels.put("mobileNumber", copy.get("user.field.mobileNumber"));
        labels.put("email", copy.get("user.field.email"));
        labels.put("imsAdress", copy.get("user.field.imsAdress"));
        labels.put("notes", copy.get("user.field.notes"));
        labels.put("apiKeyStatus", copy.get("user.field.apiKeyStatus"));
        labels.put("isBuiltInAccount", copy.get("user.field.isBuiltInAccount"));
        labels.put("hasApiKey", copy.get("user.field.hasApiKey"));
        if (detail) {
            labels.put("permissionAttributes", copy.get("user.field.permissionAttributes"));
        }
        return labels;
    }

    private JSONObject defaultCreateValues() {
        return JSONObject.of(
                "loginCode", "",
                "userName", "",
                "loginPasswd", "",
                "mobileNumber", "",
                "email", "",
                "imsAdress", "",
                "notes", "",
                "roleIds", List.of(),
                "permissionAttributes", List.of());
    }

    private JSONObject existingFormValues(UserInfo existing) {
        List<String> roleIds = existing.getRoles() == null ? List.of()
                : existing.getRoles().stream().map(SysRole::getId).filter(Objects::nonNull).toList();
        return JSONObject.of(
                "loginCode", Objects.toString(existing.getLoginCode(), ""),
                "userName", Objects.toString(existing.getUserName(), ""),
                "mobileNumber", Objects.toString(existing.getMobileNumber(), ""),
                "email", Objects.toString(existing.getEmail(), ""),
                "imsAdress", Objects.toString(existing.getImsAdress(), ""),
                "notes", Objects.toString(existing.getNotes(), ""),
                "roleIds", roleIds,
                "permissionAttributes", toAttributeEntries(existing.getPermissionAttributes()));
    }

    /** The member's derived attributes; values are read only for source fields the viewer may read in detail. */
    private List<DerivedPermissionAttribute> derivedAttributes(String userId, String domainId, String viewerId) {
        // The viewer's data permission is computed only when the domain derives some attribute.
        UserDataPermission[] viewer = new UserDataPermission[1];
        return userSvc.getDerivedPermissionAttributes(userId, domainId, source -> {
            if (viewer[0] == null) viewer[0] = userPermissionSvc.getDataPermission(viewerId, domainId);
            return QueryPermissions.allowed(viewer[0], source.className(), source.valueField(), QueryPermissions.Use.DETAIL);
        });
    }

    /** Read-only rows of the member's derived attributes: values come from the source class, not from this form. */
    private static JSONObject derivedAttributesField(GovernancePanelCopy copy) {
        JSONArray itemFields = JSONArray.of(
                field("/name", copy.get("user.field.permissionAttributes.name"), textControl(false, 100),
                        PanelFormFields.schema("string"), false, true, null, null, null, null, null, false),
                field("/values", copy.get("user.field.permissionAttributes.values"), selectControl(new JSONArray(), true, true),
                        PanelFormFields.arraySchema(PanelFormFields.schema("string")), false, true, null, null, null, null, null, false),
                field("/source", copy.get("user.field.derivedAttributes.source"), textControl(false, 300),
                        PanelFormFields.schema("string"), false, true, null, null, null, null, null, false));
        JSONObject control = inlineObjectArrayControl(null, null, null);
        control.put("itemFields", itemFields);
        control.put("itemKeyPath", "/name");
        JSONObject itemSchema = JSONObject.of("type", "object", "properties", JSONObject.of(
                "name", PanelFormFields.schema("string"),
                "values", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                "source", PanelFormFields.schema("string")));
        return field("/derivedAttributes", copy.get("user.field.derivedAttributes"), control,
                PanelFormFields.arraySchema(itemSchema), false, true, copy.get("user.field.derivedAttributes.readOnly"),
                null, null, null, "domainAccess", false);
    }

    private static List<Map<String, Object>> derivedAttributeEntries(
            List<DerivedPermissionAttribute> derived, GovernancePanelCopy copy) {
        List<Map<String, Object>> entries = new ArrayList<>();
        for (DerivedPermissionAttribute attribute : derived) {
            var source = attribute.source();
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("name", source.attrName());
            String origin = copy.format("user.field.derivedAttributes.sourceText", Map.of(
                    "className", source.className(), "valueField", source.valueField(),
                    "matchField", source.matchField(),
                    "accountField", copy.get("policy.variable.account." + source.accountField()),
                    "match", copy.get("user.field.derivedAttributes.match." + source.match())));
            // Values of a source field the reader may not see stay hidden: only where they come from is shown.
            entry.put("values", attribute.values() == null ? List.of() : attribute.values());
            entry.put("source", attribute.values() == null
                    ? copy.format("user.field.derivedAttributes.sourceHidden", Map.of("source", origin)) : origin);
            entries.add(entry);
        }
        return entries;
    }

    private List<Map<String, Object>> toAttributeEntries(Map<String, List<String>> attrs) {
        if (attrs == null || attrs.isEmpty()) return List.of();
        List<Map<String, Object>> list = new ArrayList<>();
        attrs.forEach((name, values) -> {
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("name", name);
            entry.put("values", values == null ? List.of() : List.copyOf(values));
            list.add(entry);
        });
        return list;
    }

    private Map<String, List<String>> parsePermissionAttributesMap(Object raw) {
        Map<String, List<String>> result = new LinkedHashMap<>();
        if (!(raw instanceof List<?> items)) return result;
        for (Object item : items) {
            if (!(item instanceof Map<?, ?> map)) continue;
            Object nameObj = map.get("name");
            String name = nameObj instanceof String s ? s.trim() : "";
            if (name.isEmpty()) continue;
            result.put(name, stringList(map.get("values")));
        }
        return result;
    }

    private List<ObjectNode> validateForm(
            String domainId,
            UserInfo existing,
            JSONObject values,
            boolean creating,
            List<SysRole> domainRoles,
            GovernancePanelCopy copy) {
        List<ObjectNode> errors = new ArrayList<>();
        String loginCode = nonBlank(values.getString("loginCode"));
        if (loginCode == null) {
            errors.add(fieldError("/loginCode", "required", copy.get("user.error.loginCodeRequired")));
        } else if (loginCode.length() > 100) {
            errors.add(fieldError("/loginCode", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 100))));
        } else {
            List<SysUser> matches = userDao.queryList(CSysUser.builder().loginCodeEqual(loginCode).active(1).build());
            boolean conflict = matches.stream().anyMatch(u -> existing == null || !Objects.equals(u.getId(), existing.getId()));
            if (conflict) {
                errors.add(fieldError("/loginCode", "already_exists", copy.get("user.error.loginCodeExists")));
            }
        }
        String userName = nonBlank(values.getString("userName"));
        if (userName == null) {
            errors.add(fieldError("/userName", "required", copy.get("user.error.userNameRequired")));
        } else if (userName.length() > 100) {
            errors.add(fieldError("/userName", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 100))));
        }
        String mobileNumber = optionalText(values, "mobileNumber");
        if (mobileNumber.length() > 50) {
            errors.add(fieldError("/mobileNumber", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 50))));
        }
        String email = optionalText(values, "email");
        if (email.length() > 120) {
            errors.add(fieldError("/email", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 120))));
        } else if (!email.isEmpty() && !EmailAddress.isValid(email)) {
            errors.add(fieldError("/email", "invalid_format", copy.get("user.error.emailInvalid")));
        }
        String imsAdress = optionalText(values, "imsAdress");
        if (imsAdress.length() > 120) {
            errors.add(fieldError("/imsAdress", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 120))));
        }
        String notes = optionalText(values, "notes");
        if (notes.length() > 500) {
            errors.add(fieldError("/notes", "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 500))));
        }
        if (creating) {
            String pwd = values.getString("loginPasswd");
            if (pwd == null || pwd.isBlank()) {
                errors.add(fieldError("/loginPasswd", "required", copy.get("user.error.passwordRequired")));
            } else if (!isStrongPassword(pwd)) {
                errors.add(fieldError("/loginPasswd", "invalid_format", copy.get("user.error.passwordWeak")));
            }
        }
        Set<String> validRoleIds = domainRoles.stream().map(SysRole::getId).collect(Collectors.toSet());
        List<String> roleIds = stringList(values.get("roleIds"));
        if (!validRoleIds.containsAll(roleIds)) {
            errors.add(fieldError("/roleIds", "invalid_option", copy.get("user.error.roleInvalid")));
        }
        Object rawAttrs = values.get("permissionAttributes");
        if (rawAttrs instanceof List<?> items) {
            Set<String> seenNames = new LinkedHashSet<>();
            for (int i = 0; i < items.size(); i++) {
                Object item = items.get(i);
                String pointer = "/permissionAttributes/" + i + "/name";
                if (!(item instanceof Map<?, ?> map)) {
                    errors.add(fieldError("/permissionAttributes/" + i, "invalid_object", copy.get("user.error.attrNameRequired")));
                    continue;
                }
                String name = map.get("name") instanceof String s ? s.trim() : "";
                if (name.isEmpty()) {
                    errors.add(fieldError(pointer, "required", copy.get("user.error.attrNameRequired")));
                } else if (name.length() > 100) {
                    errors.add(fieldError(pointer, "value_too_long", copy.format("common.error.valueTooLong", Map.of("max", 100))));
                } else if (ParameterizedRowPermissionSvc.reservedCustomName(name)) {
                    errors.add(fieldError(pointer, "invalid_option", copy.get("user.error.attrNameReserved")));
                } else if (!seenNames.add(name)) {
                    errors.add(fieldError(pointer, "already_exists", copy.format("user.error.attrNameDuplicate", Map.of("name", name))));
                }
            }
        }
        return errors;
    }

    private static String optionalText(JSONObject values, String key) {
        return Objects.toString(values.getString(key), "").trim();
    }

    private static JSONObject passwordSchema() {
        return JSONObject.of("type", "string", "format", "password", "x-secret", true, "writeOnly", true, "minLength", 8);
    }

    private JSONObject buildBodySchema(boolean creating) {
        JSONObject props = new JSONObject();
        props.put("loginCode", PanelFormFields.stringSchema(100));
        props.put("userName", PanelFormFields.stringSchema(100));
        if (creating) props.put("loginPasswd", passwordSchema());
        props.put("mobileNumber", PanelFormFields.stringSchema(50));
        props.put("email", PanelFormFields.stringSchema(120));
        props.put("imsAdress", PanelFormFields.stringSchema(120));
        props.put("notes", PanelFormFields.stringSchema(500));
        props.put("roleIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")));
        props.put("permissionAttributes", PanelFormFields.arraySchema(JSONObject.of(
                "type", "object",
                "properties", JSONObject.of(
                        "name", PanelFormFields.stringSchema(100),
                        "values", PanelFormFields.arraySchema(PanelFormFields.schema("string"))))));
        JSONArray required = creating
                ? JSONArray.of("loginCode", "userName", "loginPasswd")
                : JSONArray.of("loginCode", "userName");
        return JSONObject.of("type", "object", "properties", props, "required", required);
    }

    private UserInfo requireMemberInfo(String domainId, String userId, GovernancePanelCopy copy) {
        SysDomainMembership member = requireMembership(domainId, userId, copy);
        SysUser user = userDao.getById(userId);
        if (user == null || !Objects.equals(1, user.getActive())) {
            throw new GovernancePanelRefusal("USER_NOT_FOUND", copy.get("user.error.notFound"));
        }
        UserInfo info = SystemUtils.copy(user, UserInfo.class);
        info.setDomainId(domainId);
        info.setIsAdmin(member.getIsAdmin());
        info.setHasApiKey(userSvc.apiKeyHolders(domainId, Set.of(userId)).contains(userId));
        info.setRoles(roleSvc.getUserRoles(Set.of(userId), domainId).getOrDefault(userId, List.of()));
        info.setPermissionAttributes(userSvc.getPermissionAttributes(Set.of(userId), domainId).getOrDefault(userId, Map.of()));
        return info;
    }

    private SysDomainMembership requireMembership(String domainId, String userId, GovernancePanelCopy copy) {
        return requireMembership(findMembership(domainId, userId), copy);
    }

    private static SysDomainMembership requireMembership(SysDomainMembership member, GovernancePanelCopy copy) {
        if (member == null) {
            throw new GovernancePanelRefusal("USER_NOT_FOUND", copy.get("user.error.notFound"));
        }
        return member;
    }

    private SysDomainMembership findMembership(String domainId, String userId) {
        if (userId == null || userId.isBlank()) return null;
        return membershipDao.queryList(CSysDomainMembership.builder()
                        .domainIdEqual(domainId).userIdEqual(userId).build())
                .stream().findFirst().orElse(null);
    }

    private List<SysRole> domainRoles(String domainId) {
        return roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
                .filter(role -> !DomainMemberPolicy.isReservedRole(role))
                .sorted(Comparator.comparing(SysRole::getRoleName, Comparator.nullsLast(String::compareToIgnoreCase)))
                .toList();
    }

    private boolean isBuiltInAccount(String userId) {
        return SystemUtils.SUPER_ADMIN.equals(userId) || !membershipDao.queryList(
                CSysDomainMembership.builder().userIdEqual(userId).isAdmin(1).build()).isEmpty();
    }

    private static boolean isStrongPassword(String password) {
        return password.length() >= 8
                && UPPER.matcher(password).find()
                && LOWER.matcher(password).find()
                && SPECIAL.matcher(password).find();
    }

    private static boolean containsIgnoreCase(String text, String lowerNeedle) {
        return text != null && text.toLowerCase(Locale.ROOT).contains(lowerNeedle);
    }
}
