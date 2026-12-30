package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;

import org.springframework.stereotype.Component;

import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;

/**
 * The directory of who can act here, and under which roles.
 *
 * <p>Roles come from {@link UserPermissionSvc#getEffectiveRoleIds}, the same call the executor uses, so
 * the graph draw the same authority the platform enforces. Resolving membership rows first keeps the
 * list to this domain's subjects: an account is global, but holding a role here is not.</p>
 *
 * <p>Accounts are read in one batch rather than per membership, because a domain's member list is the
 * whole point of this call and a per-row lookup would make it a fan-out of identical reads.</p>
 */
@Component
public class MemberSubjectDirectory {
    /** One subject of the domain and the roles in effect for them here. */
    public record Subject(String id, String loginCode, String displayName, Set<String> roleIds) {}

    public record MemberIdentity(String id, String loginCode, String displayName) {}


    private final SysDomainMembershipDao membershipDao;
    private final SysUserDao userDao;
    private final UserPermissionSvc userPermissionSvc;

    public MemberSubjectDirectory(
            SysDomainMembershipDao membershipDao, SysUserDao userDao, UserPermissionSvc userPermissionSvc) {
        this.membershipDao = membershipDao;
        this.userDao = userDao;
        this.userPermissionSvc = userPermissionSvc;
    }

    public List<Subject> subjectsInDomain(String domainId) {
        return activeMemberIdentitiesInDomain(domainId).stream()
                .map(member -> new Subject(member.id(), member.loginCode(), member.displayName(),
                        userPermissionSvc.getEffectiveRoleIds(member.id(), domainId)))
                .toList();
    }

    public List<MemberIdentity> memberIdentitiesInDomain(String domainId) {
        if (domainId == null || domainId.isBlank()) return List.of();
        return readMemberIdentities(CSysDomainMembership.builder().domainIdEqual(domainId).build(), false);
    }

    public List<MemberIdentity> activeMemberIdentitiesInDomain(String domainId) {
        if (domainId == null || domainId.isBlank()) return List.of();
        return readMemberIdentities(CSysDomainMembership.builder().domainIdEqual(domainId).build(), true);
    }

    /** Resolve a frozen workflow principal reference without computing any member's roles. */
    public Optional<MemberIdentity> activeMemberByReference(String domainId, String reference) {
        if (domainId == null || domainId.isBlank() || reference == null || reference.isBlank()) {
            return Optional.empty();
        }
        List<MemberIdentity> active = activeMemberIdentitiesInDomain(domainId);
        return active.stream()
                .filter(member -> reference.equals(member.id()))
                .findFirst()
                .or(() -> active.stream()
                        .filter(member -> member.loginCode() != null
                                && reference.equalsIgnoreCase(member.loginCode()))
                        .findFirst());
    }

    public List<MemberIdentity> memberIdentitiesInDomain(String domainId, Set<String> memberIds) {
        if (domainId == null || domainId.isBlank() || memberIds.isEmpty()) return List.of();
        return readMemberIdentities(CSysDomainMembership.builder().domainIdEqual(domainId).userIds(memberIds).build(), false);
    }

    private List<MemberIdentity> readMemberIdentities(CSysDomainMembership filter, boolean activeOnly) {
        List<SysDomainMembership> memberships = membershipDao.queryList(filter);
        if (memberships.isEmpty()) return List.of();

        Set<String> userIds = memberships.stream()
                .map(SysDomainMembership::getUserId)
                .filter(Objects::nonNull)
                .collect(java.util.stream.Collectors.toSet());
        if (userIds.isEmpty()) return List.of();

        Map<String, SysUser> usersById = new HashMap<>();
        for (SysUser user : userDao.getByIds(userIds)) usersById.put(user.getId(), user);

        List<MemberIdentity> members = new ArrayList<>(userIds.size());
        for (String userId : userIds) {
            SysUser user = usersById.get(userId);
            // A membership row naming an account that no longer exists conveys nothing to display.
            if (user == null) continue;
            if (activeOnly && !DomainMembershipSvc.active(user)) {
                continue;
            }
            members.add(new MemberIdentity(
                    user.getId(),
                    user.getLoginCode(),
                    user.getUserName() == null ? user.getLoginCode() : user.getUserName()));
        }
        return members;
    }

    public long countInDomain(String domainId) {
        if (domainId == null || domainId.isBlank()) return 0;
        return membershipDao.countMembersWithAccount(domainId);
    }

    public Map<String, String> displayNamesInDomain(String domainId, Set<String> subjectIds) {
        if (domainId == null || domainId.isBlank() || subjectIds.isEmpty()) return Collections.emptyMap();
        return membershipDao.displayNames(domainId, subjectIds);
    }
}
