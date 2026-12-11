package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.authorization.PolicyTypes;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.applications.ApplicationAccess;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class ProductApplicationAccessTest {
    @Test void declarationAppliesPresentationOnlyToBuiltinApplications() {
        var registry = mock(ApplicationRegistry.class);
        var entryPolicies = mock(ApplicationEntryPolicies.class);
        var access = new ApplicationAccess(mock(UserSvc.class), registry, entryPolicies, mock(JdbcAuthorizationStore.class), null);
        var declaration = mock(ApplicationCatalog.Declaration.class);
        var app = JSONObject.of("id", "app-example", "domainId", "domain", "ownerUserId", "author",
                "kind", "product", "entry", JSONObject.of("renderer", "panels"));
        access.declare(app, declaration, true);
        access.declare(app, declaration, false);
        access.declare(JSONObject.of("id", "builtin"), declaration, true);
        verify(registry).applyBuiltinPresentation("builtin");
        verifyNoMoreInteractions(registry);
        verifyNoInteractions(entryPolicies);
    }
    @Test void newDomainSeparatesPublicOrdinaryAndRestrictedEntryPolicies() {
        var store = mock(JdbcAuthorizationStore.class);
        var members = mock(DomainMemberPolicy.class);
        when(members.require("domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
        var posts = mock(PostSvc.class);
        when(posts.createPresetPolicy(any(SysPost.class))).thenReturn("ordinary", "restricted");
        var links = mock(SysRolePostRltDao.class);
        var policies = new ApplicationEntryPolicies(members, store, posts, links);

        policies.initializeDomain("domain", "user-role", "admin-role");

        var assigned = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(links, times(2)).insert(assigned.capture());
        assertEquals(List.of("user-role", "admin-role"), assigned.getAllValues().stream().map(SysRolePostRlt::getRoleId).toList());
        assertEquals(List.of("ordinary", "restricted"), assigned.getAllValues().stream().map(SysRolePostRlt::getPostId).toList());
        var created = ArgumentCaptor.forClass(SysPost.class);
        verify(posts, times(2)).createPresetPolicy(created.capture());
        assertTrue(created.getAllValues().stream().allMatch(post -> post.getPostType() == PolicyTypes.OBJECT && post.getFullData() == 0));

        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "home/home"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents-agent-settings"), Verb.ENTER, null));
        verify(store, never()).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents-agent-detail"), Verb.ENTER, null));
        for (Kind kind : List.of(Kind.AGENT, Kind.METRIC, Kind.TRIGGER)) {
            verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", kind, ""), Verb.CREATE, null));
        }
        verify(store).grantObject(new ObjectGrant("ordinary", new ObjectTarget("domain", Kind.ENTRY, "browser/browser-data"), Verb.ENTER, null));
        verify(store, never()).grantObject(argThat(grant -> "ordinary".equals(grant.policyId()) && grant.verb() == Verb.CREATE));
        for (Kind kind : List.of(Kind.ACTION, Kind.AGENT, Kind.APPLICATION, Kind.COMPONENT, Kind.METRIC,
                Kind.PANEL, Kind.PROJECTION, Kind.READ_FUNCTION, Kind.TRIGGER, Kind.WORKFLOW, Kind.WRITE_FUNCTION)) {
            verify(store).grantObject(new ObjectGrant("restricted", new ObjectTarget("domain", kind, ""), Verb.CREATE, null));
        }
        var diagnostic = new ObjectTarget("domain", Kind.ENTRY, "operations/ops-diagnosis");
        verify(store).grantObject(new ObjectGrant("restricted", diagnostic, Verb.ENTER, null));
        verify(store, never()).grantObject(new ObjectGrant("default", diagnostic, Verb.ENTER, null));
        verify(store, never()).grantObject(new ObjectGrant("ordinary", diagnostic, Verb.ENTER, null));
    }
}
