package io.ontomato.dataengine.episteme;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SaTokenSession;
import java.util.UUID;
import org.springframework.stereotype.Component;

/** Installation grants the package to an existing role of its administrator, not to every reader. */
@Component
public class EpistemeGovernance {
    private final PostSvc policies;
    private final SysPostDao posts;
    private final SysRolePostRltDao bindings;
    private final ActionAuthorization authorization;
    private final JdbcAuthorizationStore grants;
    private final SysRoleDao roles;
    public EpistemeGovernance(PostSvc policies, SysPostDao posts, SysRolePostRltDao bindings,
            ActionAuthorization authorization, JdbcAuthorizationStore grants, SysRoleDao roles) {
        this.policies = policies; this.posts = posts; this.bindings = bindings; this.authorization = authorization; this.grants = grants;
        this.roles = roles;
    }
    public void install(User user) {
        var subject = authorization.subject(user);
        String role = roles.queryList(CSysRole.builder().domainIdEqual(user.getDomainId()).build()).stream()
            .filter(candidate -> Integer.valueOf(1).equals(candidate.getRoleType()) && subject.roles().effectiveRoleIds().contains(candidate.getId()))
            .map(candidate -> candidate.getId()).findFirst().orElseThrow(() -> new IllegalArgumentException("A domain administrator role is required for installation"));
        var existing = posts.queryList(CSysPost.builder().domainIdEqual(user.getDomainId()).postNameEqual("Episteme operators").build());
        String policy;
        if (existing.isEmpty()) {
            var post = new SysPost(); post.setDomainId(user.getDomainId()); post.setPostName("Episteme operators"); post.setPostType(PolicyTypes.OBJECT);
            policy = policies.saveOrUpdate(post);
        } else policy = existing.getFirst().getId();
        var linked = bindings.queryList(CSysRolePostRlt.builder().roleIdEqual(role).postIdEqual(policy).build());
        if (linked.isEmpty()) {
            var link = new SysRolePostRlt(); link.setId(UUID.randomUUID().toString()); link.setRoleId(role); link.setPostId(policy); link.setPostType(PolicyTypes.OBJECT);
            bindings.insert(link);
        }
        for (var operation : EpistemeActions.OPERATIONS) {
            grants.grantObject(new ObjectGrant(policy, new ObjectTarget(user.getDomainId(), Kind.ACTION,
                EpistemeActions.actionId(user.getDomainId(), operation)), Verb.EXECUTE, GrantScope.ALL));
        }
        grants.grantObject(new ObjectGrant(policy,
            io.ontomato.dataengine.applications.ApplicationCatalog.entryTarget(user.getDomainId(), "episteme", "episteme"),
            Verb.ENTER, null));
        SaTokenSession.invalidateAuthorizationCache();
    }
}
