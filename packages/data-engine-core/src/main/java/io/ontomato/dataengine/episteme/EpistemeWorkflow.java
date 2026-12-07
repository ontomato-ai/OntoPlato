package io.ontomato.dataengine.episteme;

import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.springframework.stereotype.Component;

@Component
public class EpistemeWorkflow {
    private final WorkflowService workflows;
    private final SysRoleDao roles;
    private final ActionAuthorization authorization;
    private final WorkflowDao definitions;
    public EpistemeWorkflow(WorkflowService workflows, SysRoleDao roles, ActionAuthorization authorization, WorkflowDao definitions) {
        this.workflows = workflows; this.roles = roles; this.authorization = authorization;
        this.definitions = definitions;
    }
    public static String id(String domain) {
        return UUID.nameUUIDFromBytes(("episteme-ingest:1:" + domain).getBytes(StandardCharsets.UTF_8)).toString();
    }
    public String install(User user) {
        String id = id(user.getDomainId());
        var userRoles = authorization.subject(user).roles().effectiveRoleIds();
        String role = roles.queryList(CSysRole.builder().domainIdEqual(user.getDomainId()).build()).stream()
            .filter(value -> Integer.valueOf(1).equals(value.getRoleType()) && userRoles.contains(value.getId())).map(value -> value.getRoleName()).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("An ingestion role is required"));
        var previous = workflows.queryActiveById(id, user.getDomainId());
        var operations = List.of("submit-parsed", "submit-extracted", "index", "publish");
        var actionIds = operations.stream().map(operation -> EpistemeActions.actionId(user.getDomainId(), operation)).toList();
        if (previous != null && "致知文档入库".equals(previous.getName()) && previous.getSteps().size() == 4 && previous.getSteps().stream().allMatch(step -> role.equals(step.getRoleCode()))
                && previous.getSteps().stream().map(WorkflowStep::getActionId).toList().equals(actionIds)) return id;
        var workflow = new Workflow(); workflow.setId(id); workflow.setDomainId(user.getDomainId());
        workflow.setName("致知文档入库"); workflow.setCreatedBy(user.getId()); workflow.setStatus(Workflow.STATUS_DRAFT);
        workflow.setRunClassName("episteme_document");
        var steps = new ArrayList<WorkflowStep>();
        for (String operation : operations) {
            var step = new WorkflowStep(); step.setStepNo(steps.size() + 1); step.setName(EpistemeLabels.operation(operation));
            step.setActionId(EpistemeActions.actionId(user.getDomainId(), operation)); step.setRoleCode(role);
            step.setActionType(WorkflowStep.ACTION_TYPE_EXECUTE); step.setScope(GrantScope.Kind.all); steps.add(step);
        }
        workflow.setSteps(steps);
        // Installing this fixed system asset must not grant general workflow creation to an old domain's administrator.
        var draft = workflows.queryById(id, user.getDomainId());
        if (draft != null && (!List.of("Episteme ingestion", "致知文档入库").contains(draft.getName()) || draft.getSteps().stream()
                .anyMatch(step -> !actionIds.contains(step.getActionId()))))
            throw new IllegalArgumentException("Episteme workflow ID is already in use");
        if (draft == null) definitions.insertDraft(workflow); else definitions.updateDraft(workflow);
        workflows.activate(id, user.getDomainId(), user.getId());
        return id;
    }
}
