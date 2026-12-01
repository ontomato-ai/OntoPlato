package io.ontomato.dataengine.service.sys.impl;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.service.agent.KnowledgeGovernanceService;
import org.springframework.beans.factory.ObjectProvider;

/** Test double for the optional governance collaborator injected into UserSvcImpl. */
final class GovernanceProviders {
    private GovernanceProviders() {}

    @SuppressWarnings("unchecked")
    static ObjectProvider<KnowledgeGovernanceService> noop() {
        ObjectProvider<KnowledgeGovernanceService> provider =
                (ObjectProvider<KnowledgeGovernanceService>) mock(ObjectProvider.class);
        when(provider.getObject()).thenReturn(mock(KnowledgeGovernanceService.class));
        return provider;
    }
}
