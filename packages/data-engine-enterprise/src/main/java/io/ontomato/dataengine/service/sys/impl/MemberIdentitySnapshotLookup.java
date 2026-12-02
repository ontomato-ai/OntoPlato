package io.ontomato.dataengine.service.sys.impl;

import java.util.List;
import io.ontomato.dataengine.service.sys.OrganizationSvc;

import org.springframework.stereotype.Component;

import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.service.IdentitySnapshotLookup;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;

/**
 * The enterprise snapshot: the signed-in member, their domain membership and the role codes in effect.
 *
 * <p>Roles are reported as codes ({@code roleName}) because that is the vocabulary a workflow step and
 * a business rule are written in; ids would be unreadable to the program and unstable across domains.
 * They come from the same resolution authorization uses, so a program deciding "am I the approver"
 * reads the same roles the executor would accept.</p>
 *
 * <p>The membership id is the domain-scoped identity: one person may hold several domains, and a
 * program recording provenance needs the identity of <em>this</em> participation, not just the account.
 * When the membership cannot be read the key is omitted rather than filled with a plausible value.</p>
 */
@Component
public class MemberIdentitySnapshotLookup implements IdentitySnapshotLookup {

    private final OrganizationSvc organizations;
    private final SysDomainMembershipDao membershipDao;
    private final UserPermissionSvc userPermissionSvc;

    public MemberIdentitySnapshotLookup(
            SysDomainMembershipDao membershipDao, UserPermissionSvc userPermissionSvc, OrganizationSvc organizations) {
        this.organizations = organizations;
        this.membershipDao = membershipDao;
        this.userPermissionSvc = userPermissionSvc;
    }

    @Override
    public JSONObject snapshot(User user, String domainId) {
        JSONObject snapshot = new JSONObject();
        if (user == null) {
            snapshot.put("domainId", domainId);
            return snapshot;
        }
        snapshot.put("principalId", user.getId());
        snapshot.put("domainId", domainId);
        snapshot.put("loginCode", user.getLoginCode());
        snapshot.put("userName", user.getUserName());


        SysDomainMembership membership = membership(user.getId(), domainId);
        if (membership != null) {
            snapshot.put("membershipId", membership.getId());
        }
        var facts = organizations.memberFacts(user.getId(), domainId);
        snapshot.put("organizations", facts.organizations());
        snapshot.put("positions", facts.positions());
        List<String> roles = userPermissionSvc.getRoleList(user.getId(), domainId);
        snapshot.put("roles", roles == null ? List.of() : List.copyOf(roles));
        return snapshot;
    }

    /** The member's participation in this domain, or null when they hold none. */
    private SysDomainMembership membership(String userId, String domainId) {
        if (userId == null || domainId == null) return null;
        List<SysDomainMembership> rows = membershipDao.queryList(
                CSysDomainMembership.builder().userIdEqual(userId).domainIdEqual(domainId).build());
        return rows.isEmpty() ? null : rows.get(0);
    }
}
