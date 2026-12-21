package io.ontomato.dataengine.service.sys.impl;

import java.util.Collection;
import java.util.Collections;
import java.util.List;
import java.util.Objects;
import java.util.stream.Stream;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.RequiredArgsConstructor;
import io.ontomato.dataengine.service.sys.bean.UserDetailFactory;

/** The single source of truth for membership, used for identity restoration, organization validation and permission computation alike. */
@Service
@RequiredArgsConstructor
public class DomainMembershipSvc {
    final SysDomainMembershipDao membershipDao;
    final SysDomainDao domainDao;
    final SysUserDao userDao;

    public record DomainOption(String id, String name) {}
    public record MemberStatus(String id, String name, boolean available, String reason) {}

    /** Resolves one saved member reference, including why it is no longer available. */
    public MemberStatus memberStatus(String userId, String domainId) {
        SysUser user = userDao.getById(userId);
        String name = user == null ? userId : Objects.toString(user.getUserName(), userId);
        if (user == null || !Objects.equals(1, user.getActive()))
            return new MemberStatus(userId, name, false, "deleted");
        if (!Objects.equals(1, user.getEnable()))
            return new MemberStatus(userId, name, false, "disabled");
        if (get(userId, domainId) == null || domainDao.getById(domainId) == null)
            return new MemberStatus(userId, name, false, "not-member");
        return new MemberStatus(userId, name, true, null);
    }

    /**
     * Serializes writes about the same people across requests: the users' membership rows in the domain are
     * locked for the rest of the caller's transaction, always in user-id order. Callers check the memberships
     * after taking the lock, so a removal committed while waiting is seen.
     */
    public static void lockMembers(JdbcTemplate jdbcTemplate, Collection<String> userIds, String domainId) {
        List<String> ordered = userIds.stream().distinct().sorted().toList();
        if (ordered.isEmpty()) return;
        jdbcTemplate.queryForList("SELECT id FROM sys_domain_membership WHERE domain_id = ? AND user_id IN ("
                + String.join(",", Collections.nCopies(ordered.size(), "?")) + ") ORDER BY user_id FOR UPDATE",
                String.class, Stream.concat(Stream.of(domainId), ordered.stream()).toArray());
    }

    public SysDomainMembership get(String userId, String domainId) {
        if (SystemUtils.isEmpty(userId) || SystemUtils.isEmpty(domainId)) return null;
        return membershipDao.queryList(CSysDomainMembership.builder()
                .userIdEqual(userId).domainIdEqual(domainId).build()).stream().findFirst().orElse(null);
    }

    public SysDomainMembership require(String userId, String domainId) {
        return requireActiveMember(userDao.getById(userId), domainId);
    }

    SysDomainMembership requireActiveMember(SysUser user, String domainId) {
        if (!active(user)) throw GovernanceRefusals.memberNotInDomain();
        SysDomainMembership membership = get(user.getId(), domainId);
        if (membership == null || domainDao.getById(domainId) == null) throw GovernanceRefusals.memberNotInDomain();
        return membership;
    }

    public synchronized SysDomainMembership add(String userId, String domainId, boolean admin) {
        if (!active(userDao.getById(userId)) || SystemUtils.SUPER_ADMIN.equals(userId)) {
            throw GovernanceRefusals.memberCannotJoinDomain();
        }
        if (domainDao.getById(domainId) == null) throw GovernanceRefusals.domainNotFound();
        boolean adminElsewhere = membershipDao.queryList(CSysDomainMembership.builder()
                .userIdEqual(userId).isAdmin(1).build()).stream()
                .anyMatch(member -> !Objects.equals(domainId, member.getDomainId()));
        if (adminElsewhere) throw GovernanceRefusals.memberDomainAdminElsewhere();
        SysDomainMembership existing = get(userId, domainId);
        if (existing != null) return existing;
        SysDomainMembership membership = SysDomainMembership.builder()
                .userId(userId).domainId(domainId).isAdmin(admin ? 1 : 0).build();
        return membershipDao.getById(membershipDao.insert(membership));
    }

    public List<DomainOption> domains(String userId) {
        if (!active(userDao.getById(userId))) return List.of();
        List<String> ids = membershipDao.queryList(CSysDomainMembership.builder().userIdEqual(userId).build())
                .stream().map(SysDomainMembership::getDomainId).distinct().toList();
        if (ids.isEmpty()) return List.of();
        return domainDao.getByIds(ids).stream().map(d -> new DomainOption(d.getId(), d.getName())).toList();
    }

    /** domainId may only come from the issuance choice or from verified credentials; it is never derived from user profile data. */
    public UserDetail identity(String userId, String domainId) {
        SysUser user = userDao.getById(userId);
        if (!active(user)) return null;
        if (SystemUtils.SUPER_ADMIN.equals(userId)) return domainId == null ? UserDetailFactory.from(user) : null;
        SysDomainMembership membership = get(userId, domainId);
        return membership == null ? null : memberIdentity(user, membership);
    }

    public UserDetail identityForMembership(SysDomainMembership membership) {
        SysUser user = userDao.getById(membership.getUserId());
        return active(user) ? memberIdentity(user, membership) : null;
    }

    private UserDetail memberIdentity(SysUser user, SysDomainMembership membership) {
        SysDomain domain = domainDao.getById(membership.getDomainId());
        if (domain == null) return null;
        UserDetail detail = UserDetailFactory.from(user);
        detail.setDomainId(membership.getDomainId());
        detail.setDomainName(domain.getName());
        detail.setMembershipId(membership.getId());
        detail.setMembershipSeq(membership.getMembershipSeq());
        detail.setIsAdmin(Objects.equals(1, membership.getIsAdmin()) ? 1 : 0);
        return detail;
    }

    public static boolean active(SysUser user) {
        return user != null && Objects.equals(1, user.getActive()) && Objects.equals(1, user.getEnable());
    }
}
