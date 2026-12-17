package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.springframework.stereotype.Component;

@Component
public class EpistemeWorkflow {
    static final String V2_SCHEMA = "ontomato.workflow.v2";
    static final List<String> INGESTION_OPERATIONS = List.of("submit-parsed", "index", "publish", "submit-extracted");
    static final List<String> APPROVAL_OPERATIONS = List.of("adopt-claim", "adopt-proposal", "apply-schema-proposal");

    /** Outcome of reconciling Episteme workflows for one domain. */
    public record ReconcileResult(String ingestionWorkflowId, boolean ingestionUpdated, List<String> approvalsCreated) {
        public boolean changed() {
            return ingestionUpdated || !approvalsCreated.isEmpty();
        }
    }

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
        if (!APPROVAL_OPERATIONS.contains(operation))
            throw new IllegalArgumentException("Unknown knowledge approval workflow");
        var userRoles = authorization.subject(user).roles().effectiveRoleIds();
        var role = roles.queryList(CSysRole.builder().domainIdEqual(user.getDomainId()).build()).stream()
            .filter(value -> Integer.valueOf(1).equals(value.getRoleType()) && userRoles.contains(value.getId())).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("A domain administrator is required to install the extension workflow"));
        installApprovalForRole(user.getDomainId(), user.getId(), role.getRoleName(), operation);
        return extensionId(user.getDomainId(), operation);
    }

    public String install(User user) {
        var userRoles = authorization.subject(user).roles().effectiveRoleIds();
        roles.queryList(CSysRole.builder().domainIdEqual(user.getDomainId()).build()).stream()
            .filter(value -> Integer.valueOf(1).equals(value.getRoleType()) && userRoles.contains(value.getId())).map(SysRole::getRoleName).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("An ingestion role is required"));
        installIngestionForRole(user.getDomainId(), user.getId(), DomainMemberPolicy.ROLE_NAME);
        return id(user.getDomainId());
    }

    /**
     * Reconciles the domain's Episteme ingestion workflow (and any enabled extension approval workflows)
     * using the same canonical v2 definition and validation logic as {@link #install(User)}.
     */
    public ReconcileResult reconcile(String domainId, String actorUserId, Set<String> availableApprovalOperations) {
        String roleName = resolveDomainAdminRoleName(domainId);
        boolean ingestionUpdated = installIngestionForRole(domainId, actorUserId, DomainMemberPolicy.ROLE_NAME);
        List<String> approvalsCreated = new ArrayList<>();
        if (availableApprovalOperations != null) {
            for (String operation : APPROVAL_OPERATIONS) {
                if (availableApprovalOperations.contains(operation)
                        && installApprovalForRole(domainId, actorUserId, roleName, operation)) {
                    approvalsCreated.add(operation);
                }
            }
        }
        return new ReconcileResult(id(domainId), ingestionUpdated, List.copyOf(approvalsCreated));
    }

    private String resolveDomainAdminRoleName(String domainId) {
        List<SysRole> adminRoles = roles.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
                .filter(value -> Integer.valueOf(1).equals(value.getRoleType())
                        && value.getRoleName() != null && !value.getRoleName().isBlank())
                .toList();
        if (adminRoles.isEmpty()) {
            throw new IllegalArgumentException("An ingestion role is required");
        }
        Workflow existing = workflows.queryById(id(domainId), domainId);
        if (existing != null && existing.getSteps() != null) {
            for (WorkflowStep step : existing.getSteps()) {
                String existingRole = step == null ? null : step.getRoleCode();
                if (existingRole != null && adminRoles.stream().anyMatch(r -> existingRole.equals(r.getRoleName()))) {
                    return existingRole;
                }
            }
        }
        return adminRoles.getFirst().getRoleName();
    }

    private boolean installApprovalForRole(String domainId, String actorUserId, String roleName, String operation) {
        if (!APPROVAL_OPERATIONS.contains(operation))
            throw new IllegalArgumentException("Unknown knowledge approval workflow");
        String id = extensionId(domainId, operation);
        String action = EpistemeActions.actionId(domainId, operation);
        var previous = workflows.queryActiveById(id, domainId);
        if (previous != null) {
            if (!isManagedApproval(previous, operation, action))
                throw new IllegalArgumentException("Extension workflow ID is already in use");
            if (approvalDefinition(domainId, roleName, operation).equals(previous.getDefinition())) return false;
        }
        var workflow = new Workflow();
        workflow.setId(id); workflow.setDomainId(domainId);
        workflow.setName("本体增强知识库·" + EpistemeLabels.operation(operation));
        workflow.setCreatedBy(actorUserId); workflow.setStatus(Workflow.STATUS_DRAFT);
        workflow.setRunClassName(operation.equals("adopt-claim") ? "episteme_assertion" : "episteme_proposal");
        workflow.setDefinition(approvalDefinition(domainId, roleName, operation));
        workflow.setSteps(WorkflowDao.parseDefinitionSteps(workflow.getDefinition()));
        var draft = workflows.queryById(id, domainId);
        if (draft == null) definitions.insertDraft(workflow);
        else {
            if (!isManagedApproval(draft, operation, action))
                throw new IllegalArgumentException("Extension workflow draft ID is already in use");
            definitions.updateDraft(workflow);
        }
        workflows.activate(id, domainId, actorUserId);
        return true;
    }

    private static boolean isManagedApproval(Workflow workflow, String operation, String action) {
        var steps = workflow.getSteps();
        if (steps != null && !steps.isEmpty())
            return steps.size() == 1 && action.equals(steps.getFirst().getActionId());
        // Legacy published approvals lost their step projection when no v2 definition was stored.
        return (workflow.getDefinition() == null || workflow.getDefinition().isEmpty())
            && ("本体增强知识库·" + EpistemeLabels.operation(operation)).equals(workflow.getName())
            && (operation.equals("adopt-claim") ? "episteme_assertion" : "episteme_proposal").equals(workflow.getRunClassName());
    }

    /** Canonical human task graphs are required by the execution projection. */
    static JSONObject approvalDefinition(String domain, String role, String operation) {
        var actor = JSONObject.of("expansion", JSONObject.of("kind", "none"), "multiplicity", "single",
            "eligible", JSONObject.of("kind", "role", "roleCode", role), "dispatch", "claim",
            "selector", JSONObject.of("kind", "none"), "timing", "onClaim");
        var node = JSONObject.of("kind", "task", "id", "s1", "name", EpistemeLabels.operation(operation),
            "capability", "action:" + EpistemeActions.actionId(domain, operation), "performer", "human", "actor", actor,
            "invocationMode", "manual", "executionIdentity", "actor", "startPolicy", "onEnter", "completionPolicy", "all",
            "authorization", JSONObject.of("roleCode", role, "scope", "all"), "input", new JSONObject(), "caseScoped", true);
        return JSONObject.of("schema", V2_SCHEMA, "startNode", "s1", "nodes", JSONArray.of(node), "transitions", new JSONArray());
    }

    private boolean installIngestionForRole(String domainId, String actorUserId, String roleName) {
        String id = id(domainId);
        var previous = workflows.queryActiveById(id, domainId);
        var actionIds = ingestionActionIds(domainId);
        if (previous != null && "致知文档入库".equals(previous.getName())
                && hasValidIngestionDefinition(previous.getDefinition(), roleName, actionIds)) {
            return false;
        }
        var definition = ingestionDefinition(domainId, roleName);
        var workflow = new Workflow(); workflow.setId(id); workflow.setDomainId(domainId);
        workflow.setName("致知文档入库"); workflow.setCreatedBy(actorUserId); workflow.setStatus(Workflow.STATUS_DRAFT);
        workflow.setRunClassName("episteme_document");
        workflow.setDefinition(definition);
        workflow.setSteps(WorkflowDao.parseDefinitionSteps(definition));
        // Installing this fixed system asset must not grant general workflow creation to an old domain's administrator.
        var draft = workflows.queryById(id, domainId);
        if (draft != null && (!List.of("Episteme ingestion", "致知文档入库").contains(draft.getName())
                || (draft.getSteps() != null && draft.getSteps().stream()
                    .anyMatch(step -> !actionIds.contains(step.getActionId())))))
            throw new IllegalArgumentException("Episteme workflow ID is already in use");
        if (draft == null) definitions.insertDraft(workflow); else definitions.updateDraft(workflow);
        workflows.activate(id, domainId, actorUserId);
        return true;
    }

    static List<String> ingestionActionIds(String domainId) {
        return INGESTION_OPERATIONS.stream()
            .map(operation -> EpistemeActions.actionId(domainId, operation))
            .toList();
    }

    /**
     * Canonical ingestion runs admit domain members; every native action still checks the requester's
     * ontology policy and source space write access before reading or mutating document data.
     */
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
