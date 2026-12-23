package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.function.Function;
import java.util.function.Supplier;
import java.util.stream.Collectors;

import org.springframework.stereotype.Service;
import org.springframework.web.context.request.RequestAttributes;
import org.springframework.web.context.request.RequestContextHolder;

import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.CSysDataPermission;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.OrganizationSvc.OrganizationNames;
import io.ontomato.dataengine.service.sys.OrganizationSvc.SharedScopeCoverage;
import io.ontomato.dataengine.service.sys.OrganizationSvc.UserOrganizationAuthorization;
import io.ontomato.dataengine.service.sys.RoleResolution;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc.AccountSummary;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.OrganizationRoleGrantView;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareSource;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareSource.RoleContribution;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.RequiredArgsConstructor;
import io.ontomato.dataengine.util.SaTokenSession;

@Service
@RequiredArgsConstructor
public class UserPermissionSvcImpl implements UserPermissionSvc {

    @org.springframework.beans.factory.annotation.Autowired
    private io.ontomato.dataengine.episteme.EpistemeSpaceAccess knowledgeSpaces;

    final SysRoleUserRltDao userRoleDao;

    final SysRolePostRltDao rolePostDao;

    final SysDataPermissionDao dataPermissionDao;

    final SysUserDao userDao;

    final SysRoleDao roleDao;

    final SysPostDao postDao;

    final OrganizationSvc organizationSvc;

    final ParameterizedRowPermissionSvc parameterizedRowPermissionSvc;

    final DomainMembershipSvc memberships;

    @Override
    public List<String> getRoleList(String userId, String domainId) {
        return roleNames(authorizationContext(userId, domainId));
    }

    @Override
    public Set<String> getEffectiveRoleIds(String userId, String domainId) {
        return resolveRoles(userId, domainId).effectiveRoleIds();
    }

    @Override
    public RoleResolution resolveRoles(String userId, String domainId) {
        return authorizationContext(userId, domainId).roles();
    }

    @Override
    public Set<String> getRoleOrganizationRoots(String userId, String domainId, String roleId) {
        return resolveRoles(userId, domainId).rootsForRole(roleId);
    }

    @Override
    public UserDataPermission getDataPermission(String userId, String domainId) {
        var permission = resolveDataPermissions(authorizationContext(userId, domainId)).effectiveDataPermission();
        if (knowledgeSpaces != null) knowledgeSpaces.constrain(permission, userId, domainId);
        return permission;
    }

    @Override
    public EffectivePermissionView getEffectivePermissionView(String userId, String domainId) {
        AuthorizationContext context = authorizationContext(userId, domainId);
        if (!Objects.equals(domainId, context.domainId())) throw GovernanceRefusals.userCrossDomainPermissionForbidden();
        DataPermissionResolution data = resolveDataPermissions(context);
        List<OrganizationRoleGrantView> grants = context.roles().organizationAuthorization().grants();
        Set<String> orgIds = new LinkedHashSet<>();
        Set<String> positionIds = new LinkedHashSet<>();
        Set<String> memberIds = new LinkedHashSet<>();
        Set<String> sharedRoleIds = new LinkedHashSet<>();
        grants.forEach(grant -> orgIds.add(grant.orgId()));
        grants.stream().filter(grant -> SysOrgRoleGrant.POSITION.equals(grant.grantType()))
                .forEach(grant -> positionIds.add(grant.sourceId()));
        for (ShareRows source : data.shares()) {
            OrganizationShareView share = source.coverage().share();
            orgIds.add(share.orgId());
            orgIds.addAll(source.coverage().organizationIds());
            if (SysOrgRoleGrant.POSITION.equals(share.grantType())) positionIds.add(share.sourceId());
            (SysOrgRoleGrant.POSITION.equals(share.scopeType()) ? positionIds : orgIds).add(share.targetId());
            if (share.userId() != null) memberIds.add(share.userId());
            sharedRoleIds.addAll(source.rowsByRole().keySet());
        }
        OrganizationNames names = organizationSvc.names(orgIds, positionIds, domainId);
        Map<String, AccountSummary> memberAccounts = userDao.getByIds(memberIds).stream().collect(Collectors.toMap(
                SysUser::getId, member -> new AccountSummary(member.getId(), member.getLoginCode(), member.getUserName())));
        Map<String, String> roleNames = roleDao.getByIds(sharedRoleIds).stream()
                .collect(Collectors.toMap(SysRole::getId, SysRole::getRoleName));
        List<OrganizationShareSource> shares = data.shares().stream().map(source -> new OrganizationShareSource(
                source.coverage().share(), source.coverage().organizationIds(), source.coverage().coveredUsers(),
                source.rowsByRole().entrySet().stream().map(role -> new RoleContribution(role.getKey(),
                        roleNames.get(role.getKey()), source.coverage().contributorsByRole().get(role.getKey()).size(),
                        role.getValue())).toList()))
                .toList();
        return new EffectivePermissionView(
                context.directRoles(), grants, context.effectiveRoles(),
                data.subjectDataPermission(), data.managedOrganizationDataPermission(),
                data.effectiveDataPermission(), shares,
                names.organizationPaths(), names.positionPaths(), memberAccounts);
    }

    @Override
    public User refreshCurUserPermission() {
        return SaTokenSession.refreshCurUser();
    }

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private AccountLifecycle accountLifecycle;

    @Override
    public User restoreLoginUser(String userId, String domainId) {
        if (accountLifecycle != null && !accountLifecycle.allowsMember(userId, domainId)) return null;
        var context = findAuthorizationContext(userId, domainId);
        if (context == null) return null;
        context.user().setRoles(roleNames(context));
        return context.user();
    }

    @Override
    public User populateRoles(User user) {
        if (user instanceof UserDetail detail) {
            var context = findAuthorizationContext(detail.getId(), detail.getDomainId(), () -> detail);
            detail.setRoles(roleNames(context));
        }
        return user;
    }

    private List<String> roleNames(AuthorizationContext context) {
        return context.effectiveRoles().stream().map(SysRole::getRoleName).distinct().toList();
    }

    private record Subject(String userId, String domainId) {}

    private static final class AuthorizationScope {
        private final Map<Subject, AuthorizationContext> subjects = new HashMap<>();
        private final Map<String, Optional<SysRole>> domainMemberRoles = new HashMap<>();
    }

    private static final String REQUEST_AUTHORIZATION = UserPermissionSvcImpl.class.getName() + ".authorization";
    private static final ThreadLocal<AuthorizationScope> backgroundAuthorization = new ThreadLocal<>();

    @Override
    public <T> T withReadAuthorization(String userId, String domainId, java.util.function.Supplier<T> read) {
        if (RequestContextHolder.getRequestAttributes() != null || backgroundAuthorization.get() != null) {
            return read.get();
        }
        backgroundAuthorization.set(new AuthorizationScope());
        try {
            return read.get();
        } finally {
            backgroundAuthorization.remove();
        }
    }

    public static void invalidateCurrentAuthorization() {
        RequestAttributes request = RequestContextHolder.getRequestAttributes();
        if (request != null) request.removeAttribute(REQUEST_AUTHORIZATION, RequestAttributes.SCOPE_REQUEST);
        AuthorizationScope background = backgroundAuthorization.get();
        if (background != null) {
            background.subjects.clear();
            background.domainMemberRoles.clear();
        }
    }

    private AuthorizationContext authorizationContext(String userId, String domainId) {
        SystemUtils.assertParamNotEmpty(userId, "userId");
        var context = findAuthorizationContext(userId, domainId);
        if (context == null) throw GovernanceRefusals.memberNotInDomain();
        return context;
    }

    @Override
    public boolean hasResolvedDomainMember(String userId, String domainId) {
        var request = RequestContextHolder.getRequestAttributes();
        var scope = request == null ? null
                : (AuthorizationScope) request.getAttribute(REQUEST_AUTHORIZATION, RequestAttributes.SCOPE_REQUEST);
        return scope != null && scope.subjects.containsKey(new Subject(userId, domainId));
    }

    private AuthorizationContext findAuthorizationContext(String userId, String domainId) {
        return findAuthorizationContext(userId, domainId, () -> {
            var apiKey = ApiKeyRequest.current();
            if (apiKey != null && Objects.equals(userId, apiKey.user().getId())
                    && Objects.equals(domainId, apiKey.user().getDomainId())) return apiKey.user();
            return memberships.identity(userId, domainId);
        });
    }

    private AuthorizationContext findAuthorizationContext(String userId, String domainId, Supplier<UserDetail> member) {
        RequestAttributes request = RequestContextHolder.getRequestAttributes();
        AuthorizationScope scope;
        if (request != null) {
            scope = (AuthorizationScope) request.getAttribute(REQUEST_AUTHORIZATION, RequestAttributes.SCOPE_REQUEST);
            if (scope == null) {
                scope = new AuthorizationScope();
                request.setAttribute(REQUEST_AUTHORIZATION, scope, RequestAttributes.SCOPE_REQUEST);
            }
        } else {
            scope = backgroundAuthorization.get();
        }
        if (scope == null) return loadAuthorizationContext(member.get(), null);
        AuthorizationScope currentScope = scope;
        return currentScope.subjects.computeIfAbsent(new Subject(userId, domainId),
                subject -> loadAuthorizationContext(member.get(), currentScope));
    }

    private AuthorizationContext loadAuthorizationContext(UserDetail user, AuthorizationScope scope) {
        if (user == null) return null;

        String userId = user.getId();
        String domainId = user.getDomainId();
        Set<String> assignedDirectRoleIds = userRoleDao.queryList(CSysRoleUserRlt.builder()
                .userIdEqual(userId).build()).stream().map(SysRoleUserRlt::getRoleId)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        UserOrganizationAuthorization organizationAuthorization =
                organizationSvc.getUserAuthorization(userId, domainId);
        Set<String> candidateRoleIds = new LinkedHashSet<>(assignedDirectRoleIds);
        candidateRoleIds.addAll(organizationAuthorization.roleIds());
        Map<String, SysRole> effectiveById = new LinkedHashMap<>();
        for (SysRole role : roleDao.getByIds(candidateRoleIds)) {
            if (Objects.equals(domainId, role.getDomainId())) {
                effectiveById.put(role.getId(), role);
            }
        }
        Set<String> implicitRoleIds = new LinkedHashSet<>();
        SysRole domainMemberRole = resolveDomainMemberRole(domainId, scope);
        if (domainMemberRole != null && domainMemberRole.getId() != null) {
            effectiveById.putIfAbsent(domainMemberRole.getId(), domainMemberRole);
            implicitRoleIds.add(domainMemberRole.getId());
        }
        List<SysRole> effectiveRoles = List.copyOf(effectiveById.values());
        List<SysRole> directRoles = effectiveRoles.stream()
                .filter(role -> assignedDirectRoleIds.contains(role.getId())).toList();
        RoleResolution roles = new RoleResolution(
                effectiveById.keySet(),
                directRoles.stream().map(SysRole::getId).collect(Collectors.toSet()),
                implicitRoleIds,
                organizationAuthorization,
                isDomainAdministrator(userId, effectiveRoles));
        return new AuthorizationContext(user, domainId, directRoles, effectiveRoles, roles);
    }

    private SysRole resolveDomainMemberRole(String domainId, AuthorizationScope scope) {
        if (domainId == null || domainId.isBlank()) return null;
        if (scope != null) {
            return scope.domainMemberRoles.computeIfAbsent(domainId, this::loadDomainMemberRole).orElse(null);
        }
        return loadDomainMemberRole(domainId).orElse(null);
    }

    private Optional<SysRole> loadDomainMemberRole(String domainId) {
        return roleDao.queryList(CSysRole.builder()
                        .domainIdEqual(domainId)
                        .roleType(DomainMemberPolicy.ROLE_TYPE)
                        .build()).stream()
                .filter(role -> Objects.equals(domainId, role.getDomainId()) && DomainMemberPolicy.isReservedRole(role))
                .findFirst();
    }

    private static boolean isDomainAdministrator(String userId, List<SysRole> effectiveRoles) {
        return SystemUtils.SUPER_ADMIN.equals(userId)
                || effectiveRoles.stream().anyMatch(role -> Integer.valueOf(1).equals(role.getRoleType()));
    }

    private List<String> postIds(Collection<String> roleIds, Integer postType, String domainId) {
        return postIdsByRole(roleIds, postType, domainId).values().stream()
                .flatMap(Set::stream).distinct().toList();
    }

    private Map<String, Set<String>> postIdsByRole(
            Collection<String> roleIds, Integer postType, String domainId) {
        if (SystemUtils.isEmpty(roleIds)) return Map.of();
        List<SysRolePostRlt> relations = rolePostDao.queryList(CSysRolePostRlt.builder()
                .postType(postType).roleIds(new LinkedHashSet<>(roleIds)).build());
        Set<String> validPostIds = postDao.getByIds(relations.stream().map(SysRolePostRlt::getPostId)
                .collect(Collectors.toSet())).stream()
                .filter(post -> Objects.equals(domainId, post.getDomainId()))
                .filter(post -> Objects.equals(postType, post.getPostType()))
                .map(SysPost::getId).collect(Collectors.toSet());
        Map<String, Set<String>> result = new HashMap<>();
        relations.stream().filter(relation -> validPostIds.contains(relation.getPostId()))
                .forEach(relation -> result.computeIfAbsent(relation.getRoleId(), ignored -> new LinkedHashSet<>())
                        .add(relation.getPostId()));
        return result;
    }

    private DataPermissionResolution resolveDataPermissions(AuthorizationContext context) {
        Map<String, Object> jsonRule = parameterizedRowPermissionSvc.jsonRule(context.domainId());
        Set<String> classNames = parameterizedRowPermissionSvc.classNames(jsonRule);
        // One computation reads each derived attribute once per batch of members, however many rules reference it.
        DerivedAttributeReads reads = new DerivedAttributeReads();
        List<String> dataPostIds = postIds(context.roles().effectiveRoleIds(), PolicyTypes.BUSINESS_DATA, context.domainId());
        UserDataPermission subject = assembleDataPermission(
                dataPostIds, ignored -> Set.of(context.user().getId()), context.domainId(), classNames, true, reads, jsonRule);

        // The shared rows are the union of what each role of each share adds with that share's contributors; the
        // effective permission view shows these same parts.
        List<SharedScopeCoverage> coverages = organizationSvc
                .getSharedGrantCoverages(context.roles().organizationAuthorization().shares(), context.domainId());
        Map<String, Set<String>> postIdsByRole = postIdsByRole(coverages.stream()
                .flatMap(coverage -> coverage.contributorsByRole().keySet().stream())
                .collect(Collectors.toSet()), PolicyTypes.BUSINESS_DATA, context.domainId());
        UserDataPermission managed = new UserDataPermission();
        List<ShareRows> shares = new ArrayList<>();
        for (SharedScopeCoverage coverage : coverages) {
            Map<String, UserDataPermission> rowsByRole = new LinkedHashMap<>();
            coverage.contributorsByRole().forEach((roleId, contributors) -> {
                UserDataPermission rows = assembleDataPermission(postIdsByRole.getOrDefault(roleId, Set.of()),
                        ignored -> contributors, context.domainId(), classNames, false, reads, jsonRule);
                managed.mergeRows(rows);
                rowsByRole.put(roleId, rows);
            });
            shares.add(new ShareRows(coverage, rowsByRole));
        }

        UserDataPermission effective = copy(subject);
        effective.mergeRows(managed);
        return new DataPermissionResolution(subject, managed, effective, shares);
    }

    private UserDataPermission assembleDataPermission(
            Collection<String> postIds,
            Function<String, Collection<String>> subjectUserIds,
            String domainId,
            Set<String> classNames,
            boolean includeFields,
            DerivedAttributeReads reads,
            Map<String, Object> jsonRule) {
        UserDataPermission result = new UserDataPermission();
        if (SystemUtils.isEmpty(postIds)) return result;
        Set<String> fullDataPostIds = postDao.getByIds(postIds).stream()
                .filter(post -> Objects.equals(domainId, post.getDomainId())
                        && PolicyTypes.isFullData(post.getPostType(), post.getFullData()))
                .map(SysPost::getId)
                .collect(Collectors.toSet());
        if (!fullDataPostIds.isEmpty()) {
            result.getFullRowPermissions().add("*");
            result.setFullData(includeFields);
        }
        Set<String> scopedPostIds = postIds.stream()
                .filter(id -> !fullDataPostIds.contains(id))
                .collect(Collectors.toCollection(LinkedHashSet::new));
        if (scopedPostIds.isEmpty()) return result;
        List<SysDataPermission> permissions = dataPermissionDao.queryList(
                CSysDataPermission.builder().postIds(scopedPostIds).build()).stream()
                .filter(permission -> classNames.contains(permission.getClassName())).toList();

        Map<String, Set<String>> rowPostsByClass = new HashMap<>();
        for (SysDataPermission permission : permissions) {
            if (!Objects.equals(1, permission.getDataType())) continue;
            result.addRowPermission(permission.getPostId(), permission.getClassName(),
                    parameterizedRowPermissionSvc.resolve(
                            permission.getPostId(), permission.getClassName(), permission.getPermission(),
                            subjectUserIds.apply(permission.getPostId()), domainId, reads, jsonRule));
            rowPostsByClass.computeIfAbsent(permission.getClassName(), ignored -> new HashSet<>())
                    .add(permission.getPostId());
        }

        Map<String, FieldPermission> fields = new HashMap<>();
        for (SysDataPermission permission : permissions) {
            if (Objects.equals(1, permission.getDataType())) continue;
            FieldPermission one = new FieldPermission(permission.getClassName());
            one.mergePermission(permission.getPermission());
            if (one.isEmpty()) continue;
            if (!rowPostsByClass.getOrDefault(permission.getClassName(), Set.of())
                    .contains(permission.getPostId())) {
                result.getFullRowPermissions().add(permission.getClassName());
            }
            if (includeFields) {
                FieldPermission merged = fields.computeIfAbsent(
                        permission.getClassName(), FieldPermission::new);
                merged.getVisibleFields().addAll(one.getVisibleFields());
                merged.getGroupableColumns().addAll(one.getGroupableColumns());
            }
        }
        fields.values().forEach(result::addFieldPermission);
        return result;
    }

    private UserDataPermission copy(UserDataPermission source) {
        UserDataPermission result = new UserDataPermission();
        result.setFullData(source.isFullData());
        result.getRowPermissions().addAll(source.getRowPermissions());
        result.getFullRowPermissions().addAll(source.getFullRowPermissions());
        for (FieldPermission field : source.getFieldPermissions()) {
            result.addFieldPermission(new FieldPermission(field.getClassName(),
                    new HashSet<>(field.getVisibleFields()), new HashSet<>(field.getGroupableColumns())));
        }
        return result;
    }

    private record AuthorizationContext(
            UserDetail user,
            String domainId,
            List<SysRole> directRoles,
            List<SysRole> effectiveRoles,
            RoleResolution roles) {}

    private record DataPermissionResolution(
            UserDataPermission subjectDataPermission,
            UserDataPermission managedOrganizationDataPermission,
            UserDataPermission effectiveDataPermission,
            List<ShareRows> shares) {}

    /** The rows each contributing role of one share adds, bound with that share's contributors. */
    private record ShareRows(SharedScopeCoverage coverage, Map<String, UserDataPermission> rowsByRole) {}

}
