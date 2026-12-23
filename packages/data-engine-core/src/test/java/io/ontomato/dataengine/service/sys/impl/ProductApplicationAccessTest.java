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
import io.ontomato.dataengine.service.authorization.AuthorizationWildcards;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import io.ontomato.dataengine.service.authorization.DomainDefaultObjectGrants;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.applications.ApplicationAccess;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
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
        Map<String, SysPost> created = new LinkedHashMap<>();
        when(posts.createPresetPolicy(any(SysPost.class))).thenAnswer(call -> {
            SysPost post = call.getArgument(0);
            String policyId = "policy-" + created.size();
            created.put(policyId, post);
            return policyId;
        });
        var links = mock(SysRolePostRltDao.class);
        var policies = new ApplicationEntryPolicies(members, store, posts, links,
                mock(io.ontomato.dataengine.productstorage.GovernedEntryDependencies.class),
                mock(io.ontomato.dataengine.productstorage.PresetAgentInitializer.class));

        policies.initializeDomain("domain", "user-role", "admin-role");

        var assigned = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(links, times(created.size())).insert(assigned.capture());
        var ordinary = policiesByType(assigned.getAllValues(), "user-role");
        var administrator = policiesByType(assigned.getAllValues(), "admin-role");
        assertEquals(Set.of(PolicyTypes.OBJECT, PolicyTypes.MANAGEMENT), ordinary.keySet());
        assertEquals(Set.of(PolicyTypes.OBJECT, PolicyTypes.MANAGEMENT, PolicyTypes.BUSINESS_DATA), administrator.keySet());
        assertTrue(PolicyTypes.isFullData(PolicyTypes.BUSINESS_DATA,
                created.get(administrator.get(PolicyTypes.BUSINESS_DATA)).getFullData()));
        assertTrue(java.util.Collections.disjoint(ordinary.values(), administrator.values()));

        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "home/home"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents-agent-settings"), Verb.ENTER, null));
        verify(store).grantObject(new ObjectGrant("default", new ObjectTarget("domain", Kind.ENTRY, "agents/agents-agent-detail"), Verb.ENTER, null));
        for (String operation : DomainMemberPolicy.DEFAULT_MANAGEMENT_OPERATIONS) {
            verify(store).grantManagementOperation("domain", "interface-default", operation);
        }
        for (String operation : DomainDefaultObjectGrants.userManagementOperations()) {
            verify(store).grantManagementOperation("domain", ordinary.get(PolicyTypes.MANAGEMENT), operation);
        }
        verify(store).grantObject(new ObjectGrant(ordinary.get(PolicyTypes.OBJECT),
                new ObjectTarget("domain", Kind.ENTRY, "browser/browser-data"), Verb.ENTER, null));
        verify(store).grantManagementOperation("domain", administrator.get(PolicyTypes.MANAGEMENT), AuthorizationWildcards.ALL);
        var adminObjects = administrator.get(PolicyTypes.OBJECT);
        verify(store).grantObject(new ObjectGrant(adminObjects, new ObjectTarget("domain", Kind.ENTRY, "*"), Verb.ENTER, null));
        for (var spec : ObjectPermissionVocabulary.objectSpecs()) {
            var target = new ObjectTarget("domain", spec.kind(), AuthorizationWildcards.ALL);
            verify(store).grantObject(new ObjectGrant(adminObjects, target, spec.highestAuthorVerb(), null));
            if (spec.action()) verify(store).grantObject(new ObjectGrant(adminObjects, target, Verb.EXECUTE,
                    io.ontomato.dataengine.bean.workflow.GrantScope.ALL));
        }
        verify(store, never()).grantObject(argThat(grant -> !adminObjects.equals(grant.policyId())
                && AuthorizationWildcards.isWildcardKey(grant.target().kind(), grant.target().id())));
        verify(store, never()).grantManagementOperation(eq("domain"),
                argThat(id -> !administrator.get(PolicyTypes.MANAGEMENT).equals(id)), eq(AuthorizationWildcards.ALL));
    }

    private static Map<Integer, String> policiesByType(List<SysRolePostRlt> links, String roleId) {
        return links.stream().filter(link -> roleId.equals(link.getRoleId()))
                .collect(Collectors.toMap(SysRolePostRlt::getPostType, SysRolePostRlt::getPostId));
    }
}
