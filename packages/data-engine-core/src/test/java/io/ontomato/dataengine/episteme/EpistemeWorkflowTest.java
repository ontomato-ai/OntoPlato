package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class EpistemeWorkflowTest {
    @Test void installsOnlyTheFixedWorkflowWithoutGeneralWorkflowCreatePermission() {
        var user = new QueryAccessService.GrantUser("installer", "domain");
        var roles = mock(SysRoleDao.class); var authorization = mock(ActionAuthorization.class);
        var role = new SysRole(); role.setId("admin-role"); role.setRoleName("admin"); role.setRoleType(1);
        when(roles.queryList(any())).thenReturn(List.of(role));
        when(authorization.subject(user)).thenReturn(new SubjectContext(new VerifiedIdentity("domain", "installer", CredentialLimit.UNRESTRICTED),
            new RoleResolution(Set.of("admin-role"), Set.of(), List.of(), Set.of(), Map.of(), true), Map.of(), Set.of(), Set.of()));
        var workflows = mock(WorkflowService.class); var dao = mock(WorkflowDao.class);
        String id = new EpistemeWorkflow(workflows, roles, authorization, dao).install(user);
        verify(workflows, never()).save(any());
        verify(dao).insertDraft(argThat(workflow -> workflow.getId().equals(id) && workflow.getSteps().size() == 4
            && "installer".equals(workflow.getCreatedBy()) && "episteme_document".equals(workflow.getRunClassName())));
        verify(workflows).activate(id, "domain", "installer");
    }
}
