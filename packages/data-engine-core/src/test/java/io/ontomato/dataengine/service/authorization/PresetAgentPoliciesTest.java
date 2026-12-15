package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.mockito.Mockito.*;

import java.util.List;
import org.junit.jupiter.api.Test;

class PresetAgentPoliciesTest {
    @Test
    void initializeIfAbsentGrantsMissingPoliciesWithoutOverwritingCustomGrants() {
        var store = mock(JdbcAuthorizationStore.class);
        var roles = mock(PresetAgentRolePolicies.class);
        when(store.domainPolicy("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));

        var noGrants = new ObjectTarget("d", Kind.AGENT, "agent-none");
        var useOnly = new ObjectTarget("d", Kind.AGENT, "agent-use-only");
        var editOnly = new ObjectTarget("d", Kind.AGENT, "agent-edit-only");

        when(store.hasAnyObjectGrant(noGrants)).thenReturn(false);
        when(store.hasAnyObjectGrant(useOnly)).thenReturn(true);
        when(store.hasObjectGrant(useOnly, Verb.EDIT)).thenReturn(false);
        when(store.hasAnyObjectGrant(editOnly)).thenReturn(true);
        when(store.hasObjectGrant(editOnly, Verb.EDIT)).thenReturn(true);

        var policies = new PresetAgentPolicies(store, roles);
        policies.initializeIfAbsent("d", List.of("agent-none", "agent-use-only", "agent-edit-only"));

        // No grants at all -> receives both member USE and administrator EDIT.
        verify(store).grantObject(new ObjectGrant("member-policy", noGrants, Verb.USE, null));
        verify(roles).initialize("d", List.of("agent-none"));
        // Legacy USE-only -> receives only missing administrator EDIT without re-granting member USE.
        verify(store, never()).grantObject(new ObjectGrant("member-policy", useOnly, Verb.USE, null));
        verify(roles).initialize("d", List.of("agent-use-only"));
        // Existing EDIT (e.g. admin revoked member USE) -> untouched.
        verify(store, never()).grantObject(new ObjectGrant("member-policy", editOnly, Verb.USE, null));
        verify(roles, never()).initialize("d", List.of("agent-edit-only"));
    }
}
