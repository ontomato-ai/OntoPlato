package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.mockito.Mockito.*;

import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

class PresetAgentPoliciesTest {
    @Test
    void administratorWildcardDoesNotReplaceMemberUseOnNewPreset() {
        var store = mock(JdbcAuthorizationStore.class);
        var roles = mock(PresetAgentRolePolicies.class);
        when(store.domainPolicy("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));

        var newAgent = new ObjectTarget("d", Kind.AGENT, "new-agent");
        var existingAgent = new ObjectTarget("d", Kind.AGENT, "existing-agent");
        var memberUse = new ObjectGrant("member-policy", existingAgent, Verb.USE, null);
        when(store.objectGrants(existingAgent, Verb.USE, Set.of("member-policy"))).thenReturn(List.of(memberUse));
        when(store.objectGrants(newAgent, Verb.EDIT, Set.of("admin-policy"))).thenReturn(List.of(
                new ObjectGrant("admin-policy", new ObjectTarget("d", Kind.AGENT, "*"), Verb.EDIT, null)));

        var policies = new PresetAgentPolicies(store, roles);
        policies.initializeIfAbsent("d", List.of(newAgent.id(), existingAgent.id()));

        verify(store).grantObject(new ObjectGrant("member-policy", newAgent, Verb.USE, null));
        verify(store, never()).grantObject(memberUse);
        verify(roles).initialize("d", List.of(newAgent.id(), existingAgent.id()));
    }
}
