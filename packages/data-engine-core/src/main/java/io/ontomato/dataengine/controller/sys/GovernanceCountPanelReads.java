package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.sys.panel.OrganizationGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.RoleGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import java.util.List;
import java.util.Map;
import java.util.function.ToLongFunction;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpStatus;

@Configuration(proxyBeanMethods = false)
class GovernanceCountPanelReads {
    private final AuthorizationService authorization;

    GovernanceCountPanelReads(AuthorizationService authorization) {
        this.authorization = authorization;
    }

    @Bean
    WorkbenchPanelRead memberPanelCount(UserGovernancePanelSvc members) {
        return count("platform:User", UserController.Operations.READ, members::count);
    }

    @Bean
    WorkbenchPanelRead rolePanelCount(RoleGovernancePanelSvc roles) {
        return count("platform:Role", RoleController.Operations.READ, roles::count);
    }

    @Bean
    WorkbenchPanelRead permissionPolicyPanelCount(PermissionPolicyGovernancePanelSvc policies) {
        return count("platform:PermissionPolicy", AuthorizationPolicies.READ, policies::count);
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelCount(OrganizationGovernancePanelSvc organization) {
        return count("platform:OrgUnit", OrganizationController.Operations.READ, organization::countUnits);
    }

    private WorkbenchPanelRead count(String type, String operation, ToLongFunction<String> owner) {
        return new WorkbenchPanelRead(type, "count", (subject, parameters) -> {
            var decision = authorization.decide(subject, new Management(operation));
            if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
            return Map.of("rows", List.of(), "total", owner.applyAsLong(subject.identity().domainId()));
        });
    }
}
