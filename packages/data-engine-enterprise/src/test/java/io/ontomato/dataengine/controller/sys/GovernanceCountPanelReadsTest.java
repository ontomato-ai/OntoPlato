package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Decision;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.sys.panel.OrganizationGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.RoleGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.web.server.ResponseStatusException;

class GovernanceCountPanelReadsTest {
    private final UserGovernancePanelSvc members = mock(UserGovernancePanelSvc.class);
    private final RoleGovernancePanelSvc roles = mock(RoleGovernancePanelSvc.class);
    private final PermissionPolicyGovernancePanelSvc policies = mock(PermissionPolicyGovernancePanelSvc.class);
    private final OrganizationGovernancePanelSvc organization = mock(OrganizationGovernancePanelSvc.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final SubjectContext subject = new SubjectContext(new VerifiedIdentity("verified-domain", "u1",
            CredentialLimit.UNRESTRICTED), null, Map.of(), Set.of(), Set.of());

    @ParameterizedTest
    @CsvSource({
        "platform:User, members.read, 11",
        "platform:Role, roles.read, 22",
        "platform:PermissionPolicy, authorization.policies.read, 33",
        "platform:OrgUnit, organization.read, 44"
    })
    void countRequiresThePublicOwnersOperationAndReadsOnlyInTheVerifiedDomain(String type, String operation, long total) {
        when(authorization.decide(eq(subject), any(Management.class)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        when(members.count("verified-domain")).thenReturn(11L);
        when(roles.count("verified-domain")).thenReturn(22L);
        when(policies.count("verified-domain")).thenReturn(33L);
        when(organization.countUnits("verified-domain")).thenReturn(44L);

        try (var context = new AnnotationConfigApplicationContext()) {
            context.registerBean(AuthorizationService.class, () -> authorization);
            context.registerBean(UserGovernancePanelSvc.class, () -> members);
            context.registerBean(RoleGovernancePanelSvc.class, () -> roles);
            context.registerBean(PermissionPolicyGovernancePanelSvc.class, () -> policies);
            context.registerBean(OrganizationGovernancePanelSvc.class, () -> organization);
            context.register(GovernanceCountPanelReads.class);
            context.refresh();
            var registrations = context.getBeansOfType(WorkbenchPanelRead.class).values().stream()
                    .filter(read -> type.equals(read.type()) && "count".equals(read.name())).toList();
            assertEquals(1, registrations.size());
            var handler = registrations.getFirst().handler();
            var refusal = assertThrows(ResponseStatusException.class, () -> handler.read(subject, Map.of()));
            assertEquals(403, refusal.getStatusCode().value());
            verifyNoInteractions(members, roles, policies, organization);

            when(authorization.decide(subject, new Management(operation))).thenReturn(new Decision(true, null, null));
            assertEquals(Map.of("rows", List.of(), "total", total), handler.read(subject, Map.of()));
        }
    }
}
