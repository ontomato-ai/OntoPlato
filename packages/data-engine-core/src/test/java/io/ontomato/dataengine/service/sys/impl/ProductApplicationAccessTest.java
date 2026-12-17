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
import io.ontomato.dataengine.service.authorization.DomainDefaultObjectGrants;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.applications.ApplicationAccess;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class ProductApplicationAccessTest {
    @Test void extendsBuiltInPresentationBeforePersistingTheDeclaration() {
        var registry = mock(ApplicationRegistry.class);
        var access = new ApplicationAccess(mock(UserSvc.class), registry, mock(JdbcAuthorizationStore.class), null,
                mock(MarketInstallationStore.class));
        var declaration = mock(ApplicationCatalog.Declaration.class);
        var presentation = mock(ApplicationCatalog.Declaration.class);
        when(registry.extendBuiltinDeclaration("builtin", declaration)).thenReturn(presentation);
        assertSame(presentation, access.extendBuiltinDeclaration("builtin", declaration));
    }
    @Test void newDomainSeparatesPublicOrdinaryAndRestrictedEntryPolicies() {
        var store = mock(JdbcAuthorizationStore.class);
        var members = mock(DomainMemberPolicy.class);
        when(members.require("domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
        when(members.requireManagement("domain")).thenReturn(new PolicyRef("member", "interface-default", PolicyKind.MANAGEMENT));
        var posts = mock(PostSvc.class);
        when(posts.createPresetPolicy(any(SysPost.class))).thenReturn("ordinary", "restricted", "ordinary-reads");
        var links = mock(SysRolePostRltDao.class);
        var policies = new ApplicationEntryPolicies(members, store, posts, links,
                mock(io.ontomato.dataengine.productstorage.GovernedEntryDependencies.class),
                mock(io.ontomato.dataengine.productstorage.PresetAgentInitializer.class));

        policies.initializeDomain("domain", "user-role", "admin-role");

        var assigned = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(links, times(3)).insert(assigned.capture());
        assertEquals(List.of("user-role", "admin-role", "user-role"), assigned.getAllValues().stream().map(SysRolePostRlt::getRoleId).toList());
        assertEquals(List.of("ordinary", "restricted", "ordinary-reads"), assigned.getAllValues().stream().map(SysRolePostRlt::getPostId).toList());
        var created = ArgumentCaptor.forClass(SysPost.class);
        verify(posts, times(3)).createPresetPolicy(created.capture());
        assertEquals(List.of(PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.MANAGEMENT),
                created.getAllValues().stream().map(SysPost::getPostType).toList());
        assertTrue(created.getAllValues().stream().allMatch(post -> post.getFullData() == 0));

        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "home/home"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents-agent-settings"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents-agent-detail"), Verb.ENTER, null));
        for (String operation : DomainMemberPolicy.DEFAULT_MANAGEMENT_OPERATIONS) {
            verify(store).grantManagementOperation("domain", "interface-default", operation);
        }
        for (String operation : DomainDefaultObjectGrants.userManagementOperations()) {
            verify(store).grantManagementOperation("domain", "ordinary-reads", operation);
        }
        verify(store).grantObject(new ObjectGrant("ordinary", new ObjectTarget("domain", Kind.ENTRY, "browser/browser-data"), Verb.ENTER, null));
        verify(store, never()).grantManagementOperation(eq("domain"), eq("restricted"), anyString());
        var diagnostic = new ObjectTarget("domain", Kind.ENTRY, "operations/ops-diagnosis");
        verify(store).grantObject(new ObjectGrant("restricted", diagnostic, Verb.ENTER, null));
        verify(store, never()).grantObject(new ObjectGrant("default", diagnostic, Verb.ENTER, null));
        verify(store, never()).grantObject(new ObjectGrant("ordinary", diagnostic, Verb.ENTER, null));
    }
}
