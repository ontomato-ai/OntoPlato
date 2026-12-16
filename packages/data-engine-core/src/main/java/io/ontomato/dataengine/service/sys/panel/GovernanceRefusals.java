package io.ontomato.dataengine.service.sys.panel;

import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.OwnerRefusal;
import java.util.Map;
import org.springframework.context.i18n.LocaleContextHolder;

/**
 * Single definition point for localized Tier-2 governance refusals shared across domain services,
 * panel services, and REST controllers. Every refusal carries a stable upper-case owner code and
 * a message resolved in the current request's locale via {@link GovernancePanelCopy}.
 */
public final class GovernanceRefusals {
    private GovernanceRefusals() {}

    public static GovernancePanelCopy currentCopy() {
        return GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
    }

    public static OwnerRefusal of(String code, String key) {
        return new OwnerRefusal(code, currentCopy().get(key));
    }

    public static OwnerRefusal of(String code, String key, Map<String, ?> params) {
        return new OwnerRefusal(code, currentCopy().format(key, params));
    }

    // Domain context
    public static OwnerRefusal domainNotFound() {
        return of("DOMAIN_NOT_FOUND", "domain.error.notFound");
    }

    public static OwnerRefusal domainContextRequired() {
        return of("DOMAIN_CONTEXT_REQUIRED", "domain.error.contextRequired");
    }

    // Member & user governance
    public static OwnerRefusal memberNotInDomain() {
        return of("MEMBER_NOT_IN_DOMAIN", "user.error.notFound");
    }

    public static OwnerRefusal memberCannotJoinDomain() {
        return of("MEMBER_CANNOT_JOIN_DOMAIN", "user.error.cannotJoinDomain");
    }

    public static OwnerRefusal memberDomainAdminElsewhere() {
        return of("MEMBER_DOMAIN_ADMIN_ELSEWHERE", "user.error.domainAdminElsewhere");
    }

    public static OwnerRefusal userAlreadyDomainMember() {
        return of("USER_ALREADY_DOMAIN_MEMBER", "user.error.alreadyMember");
    }

    public static OwnerFieldRefusal userLoginCodeExists() {
        return new OwnerFieldRefusal(
                "USER_LOGIN_CODE_EXISTS",
                "/loginCode",
                "already_exists",
                currentCopy().get("user.error.loginCodeExists"));
    }

    public static OwnerRefusal userBuiltinLoginCodeProtected() {
        return of("USER_BUILTIN_LOGIN_CODE_PROTECTED", "user.readonly.builtinLoginCode");
    }

    public static OwnerRefusal userBuiltinAdminProtected() {
        return of("USER_BUILTIN_ADMIN_PROTECTED", "user.unavailable.builtinAdminRemove");
    }

    public static OwnerRefusal userBuiltinDisableProtected() {
        return of("USER_BUILTIN_DISABLE_PROTECTED", "user.unavailable.builtinDisable");
    }

    public static OwnerRefusal userBuiltinDeleteProtected() {
        return of("USER_BUILTIN_DELETE_PROTECTED", "user.unavailable.builtinDelete");
    }

    public static OwnerRefusal userNotFound() {
        return of("USER_NOT_FOUND", "user.error.globalNotFound");
    }

    public static OwnerRefusal userSuperAdminRequired() {
        return of("USER_SUPER_ADMIN_REQUIRED", "user.error.superAdminRequired");
    }

    public static OwnerRefusal userApiKeyNotFound() {
        return of("USER_API_KEY_NOT_FOUND", "user.error.apiKeyNotFound");
    }

    public static OwnerRefusal userApiKeyNameInvalid() {
        return of("USER_API_KEY_NAME_INVALID", "user.error.apiKeyNameInvalid");
    }

    public static OwnerRefusal userBuiltinImportForbidden(String loginCode) {
        return of("USER_BUILTIN_IMPORT_FORBIDDEN", "user.error.builtinImportForbidden", Map.of("loginCode", loginCode));
    }

    public static OwnerRefusal userDeletedImportForbidden(String loginCode) {
        return of("USER_DELETED_IMPORT_FORBIDDEN", "user.error.deletedImportForbidden", Map.of("loginCode", loginCode));
    }

    public static OwnerRefusal userDisabledImportForbidden(String loginCode) {
        return of("USER_DISABLED_IMPORT_FORBIDDEN", "user.error.disabledImportForbidden", Map.of("loginCode", loginCode));
    }

    public static OwnerRefusal userAttrNameRequired() {
        return of("USER_ATTR_NAME_REQUIRED", "user.error.attrNameRequired");
    }

    public static OwnerRefusal userAttrNameReserved() {
        return of("USER_ATTR_NAME_RESERVED", "user.error.attrNameReserved");
    }

    public static OwnerRefusal userAttrNameDuplicate(String name) {
        return of("USER_ATTR_NAME_DUPLICATE", "user.error.attrNameDuplicate", Map.of("name", name));
    }

    public static OwnerRefusal userCrossDomainPermissionForbidden() {
        return of("USER_CROSS_DOMAIN_FORBIDDEN", "user.error.crossDomainPermissionForbidden");
    }

    public static OwnerRefusal policyFullDataReadOnly() {
        return of("POLICY_FULL_DATA_READ_ONLY", "policy.readonly.fullData");
    }

    // Role governance
    public static OwnerRefusal roleNotFound() {
        return of("ROLE_NOT_FOUND", "role.error.notFound");
    }

    public static OwnerRefusal roleNameTooLong() {
        return of("ROLE_NAME_TOO_LONG", "role.error.nameTooLong");
    }

    public static OwnerRefusal roleDescTooLong() {
        return of("ROLE_DESC_TOO_LONG", "role.error.descTooLong");
    }

    public static OwnerRefusal roleNameExists() {
        return of("ROLE_NAME_EXISTS", "role.error.nameExists");
    }

    public static OwnerRefusal roleDomainMemberProtected() {
        return of("ROLE_DOMAIN_MEMBER_PROTECTED", "role.readonly.domainMemberManaged");
    }

    public static OwnerRefusal roleDomainMemberNameReserved() {
        return of("ROLE_DOMAIN_MEMBER_NAME_RESERVED", "role.error.domainMemberNameReserved");
    }

    public static OwnerRefusal roleBoundToUsers() {
        return of("ROLE_BOUND_TO_USERS", "role.unavailable.boundToUsers");
    }

    public static OwnerRefusal roleUsedByOrgGrants() {
        return of("ROLE_USED_BY_ORG_GRANTS", "role.unavailable.usedByOrgGrants");
    }

    // Policy (PostSvc / PostPermissionSvc)
    public static OwnerRefusal policyNotFound() {
        return of("POLICY_NOT_FOUND", "policy.error.notFound");
    }

    public static OwnerRefusal policyParentNotFound() {
        return of("POLICY_PARENT_NOT_FOUND", "policy.error.parentNotFound");
    }

    public static OwnerRefusal policyParentCycle() {
        return of("POLICY_PARENT_CYCLE", "policy.error.parentCycle");
    }

    public static OwnerRefusal policyTypeImmutable() {
        return of("POLICY_TYPE_IMMUTABLE", "policy.readonly.postTypeImmutable");
    }

    public static OwnerRefusal policyDomainMemberRenameProtected() {
        return of("POLICY_DOMAIN_MEMBER_PROTECTED", "policy.readonly.domainMemberName");
    }

    public static OwnerRefusal policyDomainMemberDeleteProtected() {
        return of("POLICY_DOMAIN_MEMBER_PROTECTED", "policy.unavailable.domainMemberDefault");
    }

    public static OwnerRefusal policyHasChildren() {
        return of("POLICY_HAS_CHILDREN", "policy.unavailable.hasChildren");
    }

    // Organization governance
    public static OwnerRefusal orgUnitNotFound() {
        return of("ORG_UNIT_NOT_FOUND", "org.unit.error.notFound");
    }

    public static OwnerRefusal orgUnitCodeExists(String code) {
        return of("ORG_UNIT_CODE_EXISTS", "org.unit.error.codeExists", Map.of("code", code));
    }

    public static OwnerRefusal orgUnitSingleRoot() {
        return of("ORG_UNIT_SINGLE_ROOT", "org.unit.error.singleRoot");
    }

    public static OwnerRefusal orgUnitParentCycle() {
        return of("ORG_UNIT_PARENT_CYCLE", "org.unit.error.parentCycle");
    }

    public static OwnerRefusal orgUnitParentNotFound() {
        return of("ORG_UNIT_PARENT_NOT_FOUND", "org.unit.error.parentNotFound");
    }

    public static OwnerRefusal orgMembershipNotFound() {
        return of("ORG_MEMBERSHIP_NOT_FOUND", "org.membership.error.notFound");
    }

    public static OwnerRefusal orgMembershipLocked() {
        return of("ORG_MEMBERSHIP_LOCKED", "org.membership.unavailable.locked");
    }

    public static OwnerRefusal orgPositionNotFound() {
        return of("ORG_POSITION_NOT_FOUND", "org.position.error.notFound");
    }

    public static OwnerRefusal orgPositionCannotMove() {
        return of("ORG_POSITION_IMMUTABLE_ORG", "org.position.error.cannotMove");
    }

    public static OwnerRefusal orgPositionHasAssignees() {
        return of("ORG_POSITION_HAS_ASSIGNEES", "org.position.unavailable.hasAssignees");
    }

    public static OwnerRefusal orgPositionReferencedByScope() {
        return of("ORG_POSITION_REFERENCED_BY_SCOPE", "org.position.unavailable.referencedByScope");
    }

    public static OwnerRefusal orgGrantEmpty() {
        return of("ORG_GRANT_EMPTY", "org.grant.error.empty");
    }

    public static OwnerRefusal orgGrantAlreadyExists() {
        return of("ORG_GRANT_ALREADY_EXISTS", "org.grant.error.alreadyExists");
    }

    public static OwnerRefusal orgGrantNotFound() {
        return of("ORG_GRANT_NOT_FOUND", "org.grant.error.staleOrRemoved");
    }

    // Identity & authentication entry points
    public static OwnerRefusal authInvalidCredentials() {
        return of("AUTH_INVALID_CREDENTIALS", "auth.error.invalidCredentials");
    }

    public static OwnerRefusal authNoAccessibleDomain() {
        return of("AUTH_NO_ACCESSIBLE_DOMAIN", "auth.error.noAccessibleDomain");
    }

    public static OwnerRefusal authDomainNotAuthorized() {
        return of("AUTH_DOMAIN_NOT_AUTHORIZED", "auth.error.domainNotAuthorized");
    }

    public static OwnerRefusal authAccountAmbiguous() {
        return of("AUTH_ACCOUNT_AMBIGUOUS", "auth.error.accountAmbiguous");
    }
}
