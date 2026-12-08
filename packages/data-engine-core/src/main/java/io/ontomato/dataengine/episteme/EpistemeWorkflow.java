package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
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
import java.util.List;
import java.util.UUID;
import org.springframework.stereotype.Component;

@Component
public class EpistemeWorkflow {
    static final String V2_SCHEMA = "ontomato.workflow.v2";
    static final List<String> INGESTION_OPERATIONS = List.of("submit-parsed", "submit-extracted", "index", "publish");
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
    public static String extensionId(String domain, String operation) {
        return UUID.nameUUIDFromBytes(("episteme-extension:1:" + domain + ":" + operation).getBytes(StandardCharsets.UTF_8)).toString();
    }

    public String installApproval(User user, String operation) {
        if (!List.of("adopt-claim", "adopt-proposal", "apply-schema-proposal").contains(operation))
            throw new IllegalArgumentException("Unknown knowledge approval workflow");
        var userRoles = authorization.subject(user).roles().effectiveRoleIds();
        var role = roles.queryList(CSysRole.builder().domainIdEqual(user.getDomainId()).build()).stream()
            .filter(value -> Integer.valueOf(1).equals(value.getRoleType()) && userRoles.contains(value.getId())).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("A domain administrator is required to install the extension workflow"));
        String id = extensionId(user.getDomainId(), operation);
        String action = EpistemeActions.actionId(user.getDomainId(), operation);
        var previous = workflows.queryActiveById(id, user.getDomainId());
        if (previous != null) {
            if (previous.getSteps().size() != 1 || !action.equals(previous.getSteps().getFirst().getActionId()))
                throw new IllegalArgumentException("Extension workflow ID is already in use");
            return id;
        }
        var workflow = new Workflow();
        workflow.setId(id); workflow.setDomainId(user.getDomainId());
        workflow.setName("本体增强知识库·" + EpistemeLabels.operation(operation));
        workflow.setCreatedBy(user.getId()); workflow.setStatus(Workflow.STATUS_DRAFT);
        workflow.setRunClassName(operation.equals("adopt-claim") ? "episteme_assertion" : "episteme_proposal");
        var step = new WorkflowStep();
        step.setStepNo(1); step.setName(EpistemeLabels.operation(operation));
        step.setActionId(action); step.setRoleCode(role.getRoleName());
        step.setActionType(WorkflowStep.ACTION_TYPE_APPROVE); step.setScope(GrantScope.Kind.all);
        step.setCaseScoped(true);
        workflow.setSteps(List.of(step));
        var draft = workflows.queryById(id, user.getDomainId());
        if (draft == null) definitions.insertDraft(workflow);
        else throw new IllegalArgumentException("Extension workflow draft ID is already in use");
        workflows.activate(id, user.getDomainId(), user.getId());
        return id;
    }

    public String install(User user) {
        String id = id(user.getDomainId());
        var userRoles = authorization.subject(user).roles().effectiveRoleIds();
        String role = roles.queryList(CSysRole.builder().domainIdEqual(user.getDomainId()).build()).stream()
            .filter(value -> Integer.valueOf(1).equals(value.getRoleType()) && userRoles.contains(value.getId())).map(value -> value.getRoleName()).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("An ingestion role is required"));
        var previous = workflows.queryActiveById(id, user.getDomainId());
        var actionIds = ingestionActionIds(user.getDomainId());
        if (previous != null && "致知文档入库".equals(previous.getName())
                && hasValidIngestionDefinition(previous.getDefinition(), role, actionIds)) {
            return id;
        }
        var definition = ingestionDefinition(user.getDomainId(), role);
        var workflow = new Workflow(); workflow.setId(id); workflow.setDomainId(user.getDomainId());
        workflow.setName("致知文档入库"); workflow.setCreatedBy(user.getId()); workflow.setStatus(Workflow.STATUS_DRAFT);
        workflow.setRunClassName("episteme_document");
        workflow.setDefinition(definition);
        workflow.setSteps(WorkflowDao.parseDefinitionSteps(definition));
        // Installing this fixed system asset must not grant general workflow creation to an old domain's administrator.
        var draft = workflows.queryById(id, user.getDomainId());
        if (draft != null && (!List.of("Episteme ingestion", "致知文档入库").contains(draft.getName())
                || (draft.getSteps() != null && draft.getSteps().stream()
                    .anyMatch(step -> !actionIds.contains(step.getActionId())))))
            throw new IllegalArgumentException("Episteme workflow ID is already in use");
        if (draft == null) definitions.insertDraft(workflow); else definitions.updateDraft(workflow);
        workflows.activate(id, user.getDomainId(), user.getId());
        return id;
    }

    static List<String> ingestionActionIds(String domainId) {
        return INGESTION_OPERATIONS.stream()
            .map(operation -> EpistemeActions.actionId(domainId, operation))
            .toList();
    }

    /** Canonical v2 graph for the four-stage Episteme document ingestion pipeline. */
    static JSONObject ingestionDefinition(String domainId, String roleCode) {
        var nodes = new JSONArray();
        var transitions = new JSONArray();
        for (int index = 0; index < INGESTION_OPERATIONS.size(); index++) {
            String operation = INGESTION_OPERATIONS.get(index);
            String nodeId = "s" + (index + 1);
            var node = new JSONObject();
            node.put("kind", "task");
            node.put("id", nodeId);
            node.put("name", EpistemeLabels.operation(operation));
            node.put("capability", "action:" + EpistemeActions.actionId(domainId, operation));
            node.put("performer", "service");
            node.put("actor", null);
            node.put("invocationMode", "automatic");
            node.put("executionIdentity", "requester");
            node.put("startPolicy", "onEnter");
            node.put("completionPolicy", "singleImmediate");
            node.put("authorization", JSONObject.of("roleCode", roleCode, "scope", GrantScope.Kind.all.name()));
            node.put("input", new JSONObject());
            nodes.add(node);
            if (index > 0) {
                transitions.add(JSONObject.of(
                    "from", "s" + index,
                    "to", nodeId,
                    "outcome", "completed",
                    "priority", 0,
                    "isDefault", true));
            }
        }
        return JSONObject.of(
            "schema", V2_SCHEMA,
            "startNode", "s1",
            "nodes", nodes,
            "transitions", transitions);
    }

    /** Verify that a stored workflow definition is a readable v2 graph matching the four ingestion stages. */
    static boolean hasValidIngestionDefinition(JSONObject definition, String roleCode, List<String> actionIds) {
        if (definition == null || !V2_SCHEMA.equals(definition.getString("schema"))
                || !"s1".equals(definition.getString("startNode"))) {
            return false;
        }
        var nodes = definition.getJSONArray("nodes");
        var transitions = definition.getJSONArray("transitions");
        if (nodes == null || nodes.size() != actionIds.size()
                || transitions == null || transitions.size() != actionIds.size() - 1) {
            return false;
        }
        for (int index = 0; index < actionIds.size(); index++) {
            var node = nodes.getJSONObject(index);
            if (node == null) return false;
            String expectedId = "s" + (index + 1);
            var auth = node.getJSONObject("authorization");
            if (!"task".equals(node.getString("kind"))
                    || !expectedId.equals(node.getString("id"))
                    || !"service".equals(node.getString("performer"))
                    || !("action:" + actionIds.get(index)).equals(node.getString("capability"))
                    || !"requester".equals(node.get("executionIdentity"))
                    || auth == null
                    || !roleCode.equals(auth.getString("roleCode"))
                    || !GrantScope.Kind.all.name().equals(auth.getString("scope"))) {
                return false;
            }
        }
        for (int index = 0; index < transitions.size(); index++) {
            var edge = transitions.getJSONObject(index);
            if (edge == null
                    || !("s" + (index + 1)).equals(edge.getString("from"))
                    || !("s" + (index + 2)).equals(edge.getString("to"))
                    || !"completed".equals(edge.getString("outcome"))) {
                return false;
            }
        }
        List<WorkflowStep> projected;
        try {
            projected = WorkflowDao.parseDefinitionSteps(definition);
        } catch (RuntimeException ignored) {
            return false;
        }
        return projected.size() == actionIds.size()
            && projected.stream().allMatch(step -> roleCode.equals(step.getRoleCode()))
            && projected.stream().map(WorkflowStep::getActionId).toList().equals(actionIds);
    }
}
