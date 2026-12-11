package io.ontomato.dataengine.panelreads;

import io.ontomato.dataengine.service.authorization.AuthorizationService;
import java.util.List;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods = false)
class ManagementAvailabilityRead {
    @Bean
    WorkbenchPanelRead managementAvailability(AuthorizationService authorization) {
        return new WorkbenchPanelRead("internal:ManagementOperation", "availability", (subject, parameters) -> {
            if (!(parameters.get("operationIds") instanceof List<?> ids) ||
                    ids.stream().anyMatch(id -> !(id instanceof String text) || text.isBlank()))
                throw new IllegalArgumentException("Expected management operation IDs");
            return authorization.decideManagement(subject, ids.stream().map(String.class::cast).toList());
        });
    }
}
