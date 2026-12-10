package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;

import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.utils.CommUtils;
import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.CSysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrantDao;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import io.ontomato.dataengine.util.SaTokenSession;

@Slf4j
@Service
@RequiredArgsConstructor
public class RoleSvcImpl implements RoleSvc {

	final SysUserDao userDao;
    final SysRoleDao roleDao;
    final SysRoleUserRltDao roleUserDao;
    final SysRolePostRltDao rolePostDao;
    final SysPostDao postDao;
    final SysOrgRoleGrantDao orgRoleGrantDao;
    final DomainMembershipSvc memberships;
    final io.ontomato.dataengine.dao.sys.SysDomainMembershipDao membershipDao;
    
    
    @Override
    public List<SysRole> getRolesByName(Collection<String> roleNames, String domainId) {
        if (CommUtils.isEmpty(roleNames)) { return new ArrayList<>(); }
        CSysRole cdt = new CSysRole();
        cdt.setRoleNames(roleNames);
        cdt.setDomainIdEqual(domainId);
        return roleDao.queryList(cdt).stream().filter(role -> !DomainMemberPolicy.isReservedRole(role)).toList();
    }

    @Override
    public Page<SysRole> getRolePage(Integer pageNum, Integer pageSize, String like, String domainId) {
        CSysRole cdt = new CSysRole();
        cdt.setDomainIdEqual(domainId);
        if (SystemUtils.isEmpty(like) || like.isBlank()) {
            return roleDao.queryPage(pageNum, pageSize, cdt);
        }
        GovernancePanelCopy copy = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag());
        List<SysRole> matched = roleDao.queryList(cdt).stream()
                .filter(role -> DomainMemberPolicy.matchesDisplayName(
                        DomainMemberPolicy.isReservedRole(role), role.getRoleName(), like, copy))
                .sorted(Comparator.comparing(
                        role -> DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy),
                        Comparator.nullsLast(String::compareToIgnoreCase)))
                .toList();
        int safePage = pageNum == null || pageNum < 1 ? 1 : pageNum;
        int safeSize = pageSize == null || pageSize < 1 ? 20 : pageSize;
        int from = Math.min((safePage - 1) * safeSize, matched.size());
        int to = Math.min(from + safeSize, matched.size());
        return new Page<>(safePage, safeSize, matched.size(), matched.subList(from, to));
    }

    @Override
    public Map<String, List<SysRole>> getUserRoles(Set<String> userIds, String domainId) {
        if (SystemUtils.isEmpty(userIds)) {
            return new HashMap<>();
        }
        CSysRoleUserRlt cdt = new CSysRoleUserRlt();
        cdt.setUserIds(userIds);
        List<SysRoleUserRlt> userRlt = roleUserDao.queryList(cdt);
        // Query roles
        Map<String, SysRole> idRoles = roleDao
                .getByIds(userRlt.stream().map(a -> a.getRoleId()).collect(Collectors.toSet())).stream()
                .filter(role -> java.util.Objects.equals(domainId, role.getDomainId()))
                .collect(Collectors.toMap(a -> a.getId(), a -> a));
        // Return value
        Map<String, List<SysRole>> r = new HashMap<>();
        for (SysRoleUserRlt rlt : userRlt) {
            SysRole sysRole = idRoles.get(rlt.getRoleId());
            if (sysRole != null) {
                List<SysRole> roles = r.computeIfAbsent(rlt.getUserId(), uid -> new ArrayList<>());
                roles.add(sysRole);
            }
        }
        return r;
    }

    @Override
    public String saveOrUpdate(SysRole role) {
        try {
            validateRoleName(role.getRoleName());
            validateRoleDescription(role.getRoleDesc());
            String id = role.getId();
            if (SystemUtils.isEmpty(id)) {
                SystemUtils.assertTrue(!DomainMemberPolicy.ROLE_NAME.equals(role.getRoleName()),
                        "The domain member role name is reserved");
                role.setId(null);
                role.setRoleType(0);
                validateRoleSave(role, null);
                id = roleDao.insert(role);
            } else {
                SysRole esRole = roleDao.getById(id);
                if (esRole != null && role.getDomainId().equals(esRole.getDomainId())) {
                    DomainMemberPolicy.requireAssignable(esRole);
                    SystemUtils.assertTrue(role.getRoleName().equals(esRole.getRoleName())
                                    || !DomainMemberPolicy.ROLE_NAME.equals(role.getRoleName()),
                            "The domain member role name is reserved");
                    SystemUtils.assertTrue(!DomainMemberPolicy.isReservedRole(role),
                            "The domain member role type is reserved");
                    if (esRole.getRoleType() != 1 || role.getRoleName().equals(esRole.getRoleName())) {
                        validateRoleSave(role, esRole);
                        roleDao.update(id, role);
                    }
                }
            }
            return id;
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private void validateRoleSave(SysRole role, SysRole current) {
        String id = role.getId();
        requireUniqueName(role, hasRoleNameConflict(role.getDomainId(), id, role.getRoleName()), "");
        boolean wasAdmin = current != null && isAdministrator(current.getRoleType());
        boolean willBeAdmin = role.getRoleType() == null ? wasAdmin : isAdministrator(role.getRoleType());
        SystemUtils.assertTrue(!willBeAdmin || wasAdmin,
                "Cannot change role " + id + " to administrator; keep its existing role_type");
        long administrators = roleDao.queryList(CSysRole.builder().domainIdEqual(role.getDomainId()).roleType(1).build())
                .stream().filter(admin -> !Objects.equals(admin.getId(), id)).count();
        requireSingleAdministrator(administrators + (willBeAdmin ? 1 : 0),
                "domain " + role.getDomainId() + ", role " + id);
    }

    @Override
    public boolean hasRoleNameConflict(String domainId, String roleId, String roleName) {
        return roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).roleNameEqual(roleName).build())
                .stream().anyMatch(other -> !Objects.equals(roleId, other.getId()));
    }

    @Override
    public void restoreRoles(String domainId, List<SysRole> roles) {
        Set<String> ids = new HashSet<>();
        Set<String> names = new HashSet<>();
        Set<Integer> reservedTypes = new HashSet<>();
        StoredConfigurationRows.forEach(roles, role -> {
            SystemUtils.assertTrue(domainId.equals(role.getDomainId()), "Invalid domain_id for role " + role.getId());
            SystemUtils.assertParamNotEmpty(role.getId(), "id");
            validateRole(role);
            SystemUtils.assertTrue(ids.add(role.getId()), "Duplicate role id " + role.getId());
            DomainMemberPolicy.requireUniqueRole(role, reservedTypes.contains(DomainMemberPolicy.ROLE_TYPE));
            if (DomainMemberPolicy.isReservedRole(role)) {
                reservedTypes.add(DomainMemberPolicy.ROLE_TYPE);
            } else if (isAdministrator(role.getRoleType()) && !reservedTypes.add(1)) {
                requireSingleAdministrator(2, "role " + role.getId());
            }
            requireUniqueName(role, !names.add(role.getRoleName()), " Change role_name for role " + role.getId() + ".");
        });
        requireSingleAdministrator(reservedTypes.contains(1) ? 1 : 0, "domain " + domainId);
        DomainMemberPolicy.requireRestoredRole(domainId, reservedTypes.contains(DomainMemberPolicy.ROLE_TYPE));
        StoredConfigurationRows.forEach(roles, role -> {
            SysRole current = roleDao.getById(role.getId());
            SystemUtils.assertTrue(current == null || domainId.equals(current.getDomainId()),
                    "Role id belongs to another domain: " + role.getId());
            if (current == null) roleDao.insertStoredRow(role);
            else roleDao.updateStoredRow(role);
        });
    }

    private static void validateRole(SysRole role) {
        validateRoleName(role.getRoleName());
        validateRoleDescription(role.getRoleDesc());
        DomainMemberPolicy.validateRole(role);
    }

    private static void validateRoleName(String name) {
        SystemUtils.assertParamNotEmpty(name, "roleName");
        SystemUtils.assertTrue(name.length() <= 50, "Role name cannot exceed 50 characters");
    }

    /** An omitted description is an empty one. */
    private static void validateRoleDescription(String description) {
        SystemUtils.assertTrue(description == null || description.length() <= 200, "Role description cannot exceed 200 characters");
    }

    private static boolean isAdministrator(Integer type) {
        return Objects.equals(type, 1);
    }

    private static void requireSingleAdministrator(long count, String location) {
        SystemUtils.assertTrue(count == 1, "Expected exactly one administrator role for " + location
                + ", found " + count + ". Set role_type to 1 on exactly one role.");
    }

    private static void requireUniqueName(SysRole role, boolean conflict, String hint) {
        SystemUtils.assertTrue(!conflict, "Role [%s] already exists!".formatted(role.getRoleName()) + hint);
    }

    @Override
    public void restoreRolePosts(String domainId, List<SysRolePostRlt> links) {
        Map<String, Set<String>> policiesByRole = new HashMap<>();
        Map<String, SysRole> roles = roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build())
                .stream().collect(Collectors.toMap(SysRole::getId, role -> role));
        StoredConfigurationRows.forEach(links, link -> {
            SysRole role = roles.get(link.getRoleId());
            SysPost policy = postDao.getById(link.getPostId());
            SystemUtils.assertNotEmpty(role, "Invalid role_id in role-policy link " + link.getId() + ": " + link.getRoleId());
            validateRolePost(link, policy, domainId);
            Set<String> bound = policiesByRole.computeIfAbsent(role.getId(), id -> new HashSet<>());
            SystemUtils.assertTrue(bound.add(link.getPostId()), "Duplicate role_id/post_id in link " + link.getId()
                    + ": " + role.getId() + "/" + link.getPostId());
            DomainMemberPolicy.validatePolicyLink(role, policy);
            DomainMemberPolicy.validateLinkCount(role, bound.size(), link.getId());
            SystemUtils.assertTrue(rolePostDao.getById(link.getId()) == null, "Role-policy link id already exists: " + link.getId());
            rolePostDao.insertStoredRow(link);
        });
        roles.values().stream().filter(DomainMemberPolicy::isReservedRole).forEach(role ->
                DomainMemberPolicy.validateLinkCount(role, policiesByRole.getOrDefault(role.getId(), Set.of()).size(), role.getId()));
    }

    private static void validateRolePost(SysRolePostRlt link, SysPost policy, String domainId) {
        SystemUtils.assertTrue(policy != null && domainId.equals(policy.getDomainId()),
                "Invalid post_id in role-policy link " + link.getId() + ": " + link.getPostId());
        SystemUtils.assertTrue(Objects.equals(policy.getPostType(), link.getPostType()),
                "post_type in role-policy link " + link.getId() + " must match policy " + link.getPostId());
    }

    @Override
    public void restoreRoleUsers(String domainId, List<SysRoleUserRlt> links) {
        Map<String, Set<String>> usersByRole = new HashMap<>();
        Map<String, SysRole> roles = roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build())
                .stream().collect(Collectors.toMap(SysRole::getId, role -> role));
        StoredConfigurationRows.forEach(links, link -> {
            SysRole role = roles.get(link.getRoleId());
            SystemUtils.assertNotEmpty(role, "Invalid role_id in role-member link " + link.getId() + ": " + link.getRoleId());
            DomainMemberPolicy.validateExplicitMemberLink(role, link);
            SystemUtils.assertTrue(memberships.get(link.getUserId(), domainId) != null,
                    "Invalid user_id in role-member link " + link.getId() + ": " + link.getUserId());
            Set<String> bound = usersByRole.computeIfAbsent(role.getId(), id -> new HashSet<>());
            SystemUtils.assertTrue(bound.add(link.getUserId()), "Duplicate role_id/user_id in link " + link.getId()
                    + ": " + role.getId() + "/" + link.getUserId());
            SystemUtils.assertTrue(roleUserDao.getById(link.getId()) == null, "Role-member link id already exists: " + link.getId());
            roleUserDao.insertStoredRow(link);
        });
        String adminRoleId = roles.values().stream().filter(role -> Objects.equals(role.getRoleType(), 1))
                .findFirst().orElseThrow().getId();
        Set<String> assigned = usersByRole.getOrDefault(adminRoleId, Set.of());
        for (var member : membershipDao.queryList(CSysDomainMembership.builder().domainIdEqual(domainId).isAdmin(1).build())) {
            SystemUtils.assertTrue(assigned.contains(member.getUserId()),
                    "Missing built-in administrator role_id/user_id link: " + adminRoleId + "/" + member.getUserId());
        }
    }

    @Override
    public void replaceRoleUserRlt(String roleId, Set<String> userIds, String domainId) {
        try {
            SystemUtils.assertParamNotEmpty(roleId, "roleId");
            SysRole role = roleDao.getById(roleId);
            if (role != null && domainId.equals(role.getDomainId())) {
                DomainMemberPolicy.requireAssignable(role);
                for (String userId : userIds) memberships.require(userId, domainId);
                userIds = new HashSet<>(userIds);
                if (Integer.valueOf(1).equals(role.getRoleType())) {
                    for (var member : membershipDao.queryList(io.ontomato.dataengine.dao.sys.CSysDomainMembership.builder()
                            .domainIdEqual(domainId).isAdmin(1).build())) userIds.add(member.getUserId());
                }
                CSysRoleUserRlt rltCdt = new CSysRoleUserRlt();
                rltCdt.setRoleId(roleId);
                roleUserDao.deleteByCdt(rltCdt);
                List<SysRoleUserRlt> rlts = new ArrayList<SysRoleUserRlt>();
                for (String userId : userIds) {
                    SysRoleUserRlt rlt = SysRoleUserRlt.builder().userId(userId).roleId(roleId).build();
                    rlts.add(rlt);
                }
                roleUserDao.insertBatch(rlts);
            }
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    @Transactional
    public void deleteById(String roleId, String domainId) {
        try {
            SystemUtils.assertParamNotEmpty(roleId, "roleId");
            SysRole role = roleDao.getById(roleId);
            if (role != null && domainId.equals(role.getDomainId()) && role.getRoleType() != 1) {
                DomainMemberPolicy.requireAssignable(role);
                CSysRoleUserRlt cdt = new CSysRoleUserRlt();
                cdt.setRoleId(roleId);
                SystemUtils.assertIsEmpty(roleUserDao.queryList(1, 1, cdt), "The role is bound to users and cannot be deleted!");
                SystemUtils.assertIsEmpty(orgRoleGrantDao.queryList(1, 1, CSysOrgRoleGrant.builder()
                        .domainIdEqual(domainId).roleIdEqual(roleId).build()), "The role is in use by organization grants and cannot be deleted!");
                CSysRolePostRlt rolePosts = new CSysRolePostRlt();
                rolePosts.setRoleIdEqual(roleId);
                rolePostDao.deleteByCdt(rolePosts);
                roleDao.deleteById(roleId);
            }
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    public void deleteUserRoleByUserIds(Set<String> userIds, String domainId) {
        try {
            if (userIds.isEmpty()) return;
            List<String> roles = roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build())
                    .stream().map(SysRole::getId).toList();
            if (!roles.isEmpty()) roleUserDao.deleteByCdt(CSysRoleUserRlt.builder()
                    .userIds(userIds).roleIds(roles).build());
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    public void addUserRolesRlt(String userId, Collection<String> roleIds, String domainId) {
        try {
            var member = memberships.require(userId, domainId);
            Set<String> selected = new HashSet<>(roleIds);
            validateRoleIds(selected, domainId);
            if (Integer.valueOf(1).equals(member.getIsAdmin())) {
                roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).roleType(1).build())
                        .stream().map(SysRole::getId).forEach(selected::add);
            }
            roleUserDao.queryList(CSysRoleUserRlt.builder().userIdEqual(userId).build())
                    .stream().map(SysRoleUserRlt::getRoleId).forEach(selected::remove);
            if (!selected.isEmpty()) roleUserDao.insertBatch(selected.stream()
                    .map(roleId -> SysRoleUserRlt.builder().userId(userId).roleId(roleId).build()).toList());
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    public void validateRoleIds(Collection<String> roleIds, String domainId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        Set<String> selected = new HashSet<>(roleIds);
        List<SysRole> roles = roleDao.getByIds(selected);
        SystemUtils.assertTrue(roles.size() == selected.size() && roles.stream()
                .allMatch(role -> domainId.equals(role.getDomainId())), "The role does not exist or does not belong to the current domain!");
        roles.forEach(DomainMemberPolicy::requireAssignable);

    }

    @Override
    public List<SysRoleUserRlt> getRoleUsers(String roleId, String domainId) {
        SystemUtils.assertParamNotEmpty(roleId, "roleId");
        SysRole role = roleDao.getById(roleId);
        if (role != null && domainId.equals(role.getDomainId())) {
            if (DomainMemberPolicy.isReservedRole(role)) {
                List<String> memberIds = membershipDao.queryList(io.ontomato.dataengine.dao.sys.CSysDomainMembership.builder()
                        .domainIdEqual(domainId).build()).stream()
                        .map(io.ontomato.dataengine.dao.sys.SysDomainMembership::getUserId).toList();
                return userDao.getByIds(memberIds).stream().filter(DomainMembershipSvc::active)
                        .map(user -> SysRoleUserRlt.builder().userId(user.getId()).roleId(roleId).build()).toList();
            }
        	CSysRoleUserRlt cdt = new CSysRoleUserRlt();
            cdt.setRoleIdEqual(roleId);
            return roleUserDao.queryList(cdt);
        } else {
        	return new ArrayList<SysRoleUserRlt>();
        }
    }

    @Override
    public List<SysRolePostRlt> getRolePosts(String roleId, String domainId) {
        SystemUtils.assertParamNotEmpty(roleId, "roleId");
        SysRole role = roleDao.getById(roleId);
        if (role != null && domainId.equals(role.getDomainId())) {
        	CSysRolePostRlt cdt = new CSysRolePostRlt();
            cdt.setRoleIdEqual(roleId);
            return rolePostDao.queryList(cdt);
        } else {
        	return new ArrayList<SysRolePostRlt>();
        }
    }

    @Override
    public void replaceRolePostRlt(String roleId, Set<String> postIds, String domainId) {
        SystemUtils.assertParamNotEmpty(roleId, "roleId");
        deleteRolePostRlt(roleId, domainId);
        addRolePostRlt(roleId, postIds, domainId);
    }

    @Override
    public void deleteRolePostRlt(String roleId, String domainId) {
        try {
            SystemUtils.assertParamNotEmpty(roleId, "roleId");
            SysRole role = roleDao.getById(roleId);
            if (role != null && domainId.equals(role.getDomainId())) {
                DomainMemberPolicy.requireAssignable(role);
                CSysRolePostRlt cdt = new CSysRolePostRlt();
                cdt.setRoleIdEqual(roleId);
                rolePostDao.deleteByCdt(cdt);
            }
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    public void addRolePostRlt(String roleId, Set<String> postIds, String domainId) {
        try {
            SystemUtils.assertParamNotEmpty(roleId, "roleId");
            SysRole role = roleDao.getById(roleId);
            if (role != null && domainId.equals(role.getDomainId()) && !SystemUtils.isEmpty(postIds)) {
                DomainMemberPolicy.requireAssignable(role);
                List<SysPost> posts = postDao.getByIds(postIds);
                List<SysRolePostRlt> list = new ArrayList<>();
                for (SysPost post : posts) {
                    if (post.getDomainId().equals(domainId)) {
                        String postId = post.getId();
                        Integer postType = post.getPostType();
                        list.add(SysRolePostRlt.builder().roleId(roleId).postId(postId).postType(postType).build());
                    }
                }
                rolePostDao.insertBatch(list);
            }
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

}
