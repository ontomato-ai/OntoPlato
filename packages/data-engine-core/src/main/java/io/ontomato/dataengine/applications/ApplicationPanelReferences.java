package io.ontomato.dataengine.applications;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryContentCandidates;
import java.util.List;
import java.util.Map;

public final class ApplicationPanelReferences {
    private ApplicationPanelReferences() {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record UseReference(String id, String panelId, Map<String, Map<String, Object>> inputs,
                                DefaultAgentTarget defaultAgent, String icon, String pageComposer) {}
    public record InitialEntryRoot(String entryId, ApplicationEntryEvents.Roots roots) {}
    public record DeliveryReferences(List<String> panels, List<String> projections) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record References(String domainId, String applicationId, String framePanelId, List<UseReference> uses, List<String> frameConversationEntryIds, DeliveryReferences delivery,
                              JsonNode theme, String icon, List<InitialEntryRoot> initialOpenEntries) {}
    public record ValidatedReferences(References references, List<EntryContentCandidates> candidates) {}

    static References registrationReferences(String domain, String applicationId, String framePanelId, List<ApplicationPanelUse> uses,
            ApplicationCatalog.Delivery delivery, JsonNode theme, String icon, List<InitialEntryRoot> initialOpenEntries) {
        return new References(domain, applicationId, framePanelId,
            uses.stream().filter(ApplicationPanelUse::panelEntry).map(use -> new UseReference(use.id(), use.panelId(), use.inputs(), use.defaultAgent(), use.icon(), use.pageComposer())).toList(),
            uses.stream().filter(ApplicationPanelUse::frameConversationEntry).map(ApplicationPanelUse::id).toList(),
            delivery == null ? new DeliveryReferences(List.of(), List.of())
                : new DeliveryReferences(delivery.panels(), delivery.projections()), theme, icon,
            initialOpenEntries.isEmpty() ? null : initialOpenEntries);
    }

}
