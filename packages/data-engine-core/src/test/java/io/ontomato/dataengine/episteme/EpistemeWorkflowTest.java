package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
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
import org.mockito.ArgumentCaptor;

class EpistemeWorkflowTest {
    private static final String DOMAIN = "domain";
    private static final String USER_ID = "installer";
    private static final String ROLE_NAME = "admin";

    private record Fixture(
            QueryAccessService.GrantUser user,
            SysRoleDao roles,
            ActionAuthorization authorization,
            WorkflowService workflows,
            WorkflowDao dao,
            EpistemeWorkflow installer) {}

    private static Fixture fixture() {
        var user = new QueryAccessService.GrantUser(USER_ID, DOMAIN);
        var roles = mock(SysRoleDao.class);
        var authorization = mock(ActionAuthorization.class);
        var role = new SysRole();
        role.setId("admin-role");
        role.setRoleName(ROLE_NAME);
        role.setRoleType(1);
        when(roles.queryList(any())).thenReturn(List.of(role));
        when(authorization.subject(user)).thenReturn(new SubjectContext(
                new VerifiedIdentity(DOMAIN, USER_ID, CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of("admin-role"), Set.of(), List.of(), Set.of(), Map.of(), true),
                Map.of(), Set.of(), Set.of()));
        var workflows = mock(WorkflowService.class);
        var dao = mock(WorkflowDao.class);
        return new Fixture(user, roles, authorization, workflows, dao,
                new EpistemeWorkflow(workflows, roles, authorization, dao));
    }

    @Test
    void installsCanonicalV2DefinitionAndProjectsStepsWithoutGeneralCreatePermission() {
        var f = fixture();
        String id = f.installer().install(f.user());

        verify(f.workflows(), never()).save(any());
        var captor = ArgumentCaptor.forClass(Workflow.class);
        verify(f.dao()).insertDraft(captor.capture());
        verify(f.workflows()).activate(id, DOMAIN, USER_ID);

        Workflow saved = captor.getValue();
        assertEquals(id, saved.getId());
        assertEquals("致知文档入库", saved.getName());
        assertEquals(USER_ID, saved.getCreatedBy());
        assertEquals("episteme_document", saved.getRunClassName());

        JSONObject definition = saved.getDefinition();
        assertNotNull(definition);
        assertEquals("ontomato.workflow.v2", definition.getString("schema"));
        assertEquals("s1", definition.getString("startNode"));
        assertEquals(4, definition.getJSONArray("nodes").size());
        assertEquals(3, definition.getJSONArray("transitions").size());
        assertTrue(EpistemeWorkflow.hasValidIngestionDefinition(
                definition, "domain_member", EpistemeWorkflow.ingestionActionIds(DOMAIN)));

        List<WorkflowStep> expectedSteps = WorkflowDao.parseDefinitionSteps(definition);
        assertEquals(4, expectedSteps.size());
        assertEquals(expectedSteps, saved.getSteps());
        assertEquals(EpistemeWorkflow.ingestionActionIds(DOMAIN),
                saved.getSteps().stream().map(WorkflowStep::getActionId).toList());
        assertTrue(saved.getSteps().stream().allMatch(step ->
                "domain_member".equals(step.getRoleCode())
                        && WorkflowStep.ACTION_TYPE_EXECUTE.equals(step.getActionType())
                        && GrantScope.Kind.all == step.getScope()
                        && "service".equals(step.getPerformer())
                        && "requester".equals(step.getExecutionIdentity())));
    }

    @Test
    void rewritesExistingActiveWorkflowWhenV2DefinitionIsMissing() {
        var f = fixture();
        String id = EpistemeWorkflow.id(DOMAIN);
        var legacyActive = new Workflow();
        legacyActive.setId(id);
        legacyActive.setDomainId(DOMAIN);
        legacyActive.setName("致知文档入库");
        legacyActive.setStatus(Workflow.STATUS_ACTIVE);
        legacyActive.setDefinition(null);
        legacyActive.setSteps(WorkflowDao.parseDefinitionSteps(EpistemeWorkflow.ingestionDefinition(DOMAIN, "domain_member")));

        var legacyDraft = new Workflow();
        legacyDraft.setId(id);
        legacyDraft.setDomainId(DOMAIN);
        legacyDraft.setName("致知文档入库");
        legacyDraft.setDefinition(null);
        legacyDraft.setSteps(List.of());

        when(f.workflows().queryActiveById(id, DOMAIN)).thenReturn(legacyActive);
        when(f.workflows().queryById(id, DOMAIN)).thenReturn(legacyDraft);

        assertEquals(id, f.installer().install(f.user()));

        var captor = ArgumentCaptor.forClass(Workflow.class);
        verify(f.dao(), never()).insertDraft(any());
        verify(f.dao()).updateDraft(captor.capture());
        verify(f.workflows()).activate(id, DOMAIN, USER_ID);
        assertTrue(EpistemeWorkflow.hasValidIngestionDefinition(
                captor.getValue().getDefinition(), "domain_member", EpistemeWorkflow.ingestionActionIds(DOMAIN)));
        assertEquals(WorkflowDao.parseDefinitionSteps(captor.getValue().getDefinition()), captor.getValue().getSteps());
    }

    @Test
    void rewritesExistingActiveWorkflowWhenV2DefinitionIsMalformed() {
        var f = fixture();
        String id = EpistemeWorkflow.id(DOMAIN);
        var malformed = new Workflow();
        malformed.setId(id);
        malformed.setDomainId(DOMAIN);
        malformed.setName("致知文档入库");
        malformed.setStatus(Workflow.STATUS_ACTIVE);
        malformed.setDefinition(JSONObject.of("schema", "legacy.v1", "nodes", List.of()));
        malformed.setSteps(List.of());

        when(f.workflows().queryActiveById(id, DOMAIN)).thenReturn(malformed);
        when(f.workflows().queryById(id, DOMAIN)).thenReturn(malformed);

        assertEquals(id, f.installer().install(f.user()));

        verify(f.dao()).updateDraft(argThat(wf -> EpistemeWorkflow.hasValidIngestionDefinition(
                wf.getDefinition(), "domain_member", EpistemeWorkflow.ingestionActionIds(DOMAIN))));
        verify(f.workflows()).activate(id, DOMAIN, USER_ID);
    }

    @Test
    void skipsRewriteWhenActiveWorkflowAlreadyHasValidV2Definition() {
        var f = fixture();
        String id = EpistemeWorkflow.id(DOMAIN);
        var validDefinition = EpistemeWorkflow.ingestionDefinition(DOMAIN, "domain_member");
        var active = new Workflow();
        active.setId(id);
        active.setDomainId(DOMAIN);
        active.setName("致知文档入库");
        active.setStatus(Workflow.STATUS_ACTIVE);
        active.setDefinition(validDefinition);
        active.setSteps(WorkflowDao.parseDefinitionSteps(validDefinition));

        when(f.workflows().queryActiveById(id, DOMAIN)).thenReturn(active);

        assertEquals(id, f.installer().install(f.user()));

        verify(f.dao(), never()).insertDraft(any());
        verify(f.dao(), never()).updateDraft(any());
        verify(f.workflows(), never()).activate(any(), any(), any());
    }

    @Test
    void reconcileRewritesLegacyWorkflowWithoutV2Definition() {
        var f = fixture();
        String id = EpistemeWorkflow.id(DOMAIN);
        var legacyActive = new Workflow();
        legacyActive.setId(id);
        legacyActive.setDomainId(DOMAIN);
        legacyActive.setName("致知文档入库");
        legacyActive.setStatus(Workflow.STATUS_ACTIVE);
        legacyActive.setDefinition(null);
        legacyActive.setSteps(WorkflowDao.parseDefinitionSteps(EpistemeWorkflow.ingestionDefinition(DOMAIN, "domain_member")));

        when(f.workflows().queryActiveById(id, DOMAIN)).thenReturn(legacyActive);
        when(f.workflows().queryById(id, DOMAIN)).thenReturn(legacyActive);

        var result = f.installer().reconcile(DOMAIN, USER_ID, Set.of());

        assertTrue(result.ingestionUpdated());
        assertTrue(result.approvalsCreated().isEmpty());
        verify(f.dao()).updateDraft(argThat(wf -> EpistemeWorkflow.hasValidIngestionDefinition(
                wf.getDefinition(), "domain_member", EpistemeWorkflow.ingestionActionIds(DOMAIN))));
        verify(f.workflows()).activate(id, DOMAIN, USER_ID);
    }

    @Test
    void reconcileSkipsAlreadyValidV2WorkflowWithZeroWrites() {
        var f = fixture();
        String id = EpistemeWorkflow.id(DOMAIN);
        var validDefinition = EpistemeWorkflow.ingestionDefinition(DOMAIN, "domain_member");
        var active = new Workflow();
        active.setId(id);
        active.setDomainId(DOMAIN);
        active.setName("致知文档入库");
        active.setStatus(Workflow.STATUS_ACTIVE);
        active.setDefinition(validDefinition);
        active.setSteps(WorkflowDao.parseDefinitionSteps(validDefinition));

        when(f.workflows().queryActiveById(id, DOMAIN)).thenReturn(active);
        when(f.workflows().queryById(id, DOMAIN)).thenReturn(active);

        var result = f.installer().reconcile(DOMAIN, USER_ID, Set.of());

        assertFalse(result.changed());
        verify(f.dao(), never()).insertDraft(any());
        verify(f.dao(), never()).updateDraft(any());
        verify(f.workflows(), never()).activate(any(), any(), any());
    }
    @Test
    void extensionApprovalsPublishHumanGraphsAndRepairLegacySteps() {
        var f = fixture();
        String operation = "apply-schema-proposal", id = EpistemeWorkflow.extensionId(DOMAIN, operation);
        var legacy = new Workflow(); legacy.setId(id); legacy.setDomainId(DOMAIN);
        legacy.setName("本体增强知识库·" + EpistemeLabels.operation(operation));
        legacy.setRunClassName("episteme_proposal"); legacy.setSteps(List.of());
        when(f.workflows().queryActiveById(id, DOMAIN)).thenReturn(legacy);
        when(f.workflows().queryById(id, DOMAIN)).thenReturn(legacy);
        assertEquals(id, f.installer().installApproval(f.user(), operation));
        var captor = ArgumentCaptor.forClass(Workflow.class);
        verify(f.dao()).updateDraft(captor.capture());
        verify(f.workflows()).activate(id, DOMAIN, USER_ID);
        var node = captor.getValue().getDefinition().getJSONArray("nodes").getJSONObject(0);
        assertEquals("human", node.getString("performer"));
        assertEquals("actor", node.getString("executionIdentity"));
        assertEquals(ROLE_NAME, node.getJSONObject("actor").getJSONObject("eligible").getString("roleCode"));
        assertEquals(WorkflowStep.ACTION_TYPE_APPROVE, captor.getValue().getSteps().getFirst().getActionType());
    }

}
