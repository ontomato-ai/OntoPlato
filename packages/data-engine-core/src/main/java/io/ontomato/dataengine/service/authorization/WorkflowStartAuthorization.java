package io.ontomato.dataengine.service.authorization;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.stereotype.Component;

/**
 * Single owner rule for who may start an active workflow, shared by manual runs and triggers.
 *
 * <p>Workflow objects carry only EDIT in the object permission vocabulary; starting a workflow
 * is admitted by the starting step's active grant ({@code workflow_step_grant}) evaluated through
 * the unified effective role expansion (including implicit {@code domain_member}).</p>
 */
@Component
public class WorkflowStartAuthorization {
    public static final String FORBIDDEN_CODE = "WORKFLOW_START_FORBIDDEN";
    private static final String CONTROL_ACTION = "wait:timer";

    public record Decision(boolean allowed, String code, String reason) {
        public static final Decision ALLOWED = new Decision(true, null, null);

        public static Decision denied(String code, String reason) {
            return new Decision(false, code, reason);
        }
    }

    private record EntrySteps(boolean valid, List<WorkflowStep> steps) {
        static final EntrySteps INVALID = new EntrySteps(false, List.of());
    }

    private final MemberCapabilityGrantLookup stepGrants;
    private final UserPermissionSvc permissions;

    public WorkflowStartAuthorization(MemberCapabilityGrantLookup stepGrants, UserPermissionSvc permissions) {
        this.stepGrants = stepGrants;
        this.permissions = permissions;
    }

    public boolean allows(String userId, Workflow workflow) {
        return decide(userId, workflow, null).allowed();
    }

    public Decision decide(String userId, Workflow workflow, String locale) {
        if (userId == null || userId.isBlank() || workflow == null
                || !Workflow.STATUS_ACTIVE.equals(workflow.getStatus())
                || workflow.getDomainId() == null || workflow.getDomainId().isBlank()
                || workflow.getVersion() == null || workflow.getVersion() < 1) {
            return Decision.denied(FORBIDDEN_CODE, formatRefusal(workflow, null, locale));
        }
        EntrySteps entry = startingSteps(workflow);
        if (!entry.valid()) {
            return Decision.denied(FORBIDDEN_CODE, formatRefusal(workflow, null, locale));
        }
        try {
            if (entry.steps().isEmpty()) {
                permissions.getEffectiveRoleIds(userId, workflow.getDomainId());
                return Decision.ALLOWED;
            }
            Map<Integer, Admission> admissions = stepGrants
                    .stepAdmissions(userId, workflow.getDomainId(), workflow.getId(), workflow.getVersion());
            for (WorkflowStep entryStep : entry.steps()) {
                Admission admission = admissions.getOrDefault(entryStep.getStepNo(), Admission.DENIED);
                if (!admission.admitted()) {
                    return Decision.denied(FORBIDDEN_CODE, formatRefusal(workflow, entryStep, locale));
                }
            }
            return Decision.ALLOWED;
        } catch (OwnerRefusal refused) {
            WorkflowStep first = entry.steps().isEmpty() ? null : entry.steps().getFirst();
            return Decision.denied(FORBIDDEN_CODE, formatRefusal(workflow, first, locale));
        }
    }

    static WorkflowStep startingStep(Workflow workflow) {
        EntrySteps entry = startingSteps(workflow);
        return entry.valid() && !entry.steps().isEmpty() ? entry.steps().getFirst() : null;
    }

    private static EntrySteps startingSteps(Workflow workflow) {
        List<WorkflowStep> steps = workflow.getSteps();
        if ((steps == null || steps.isEmpty()) && workflow.getDefinition() != null) {
            steps = WorkflowDao.parseDefinitionSteps(workflow.getDefinition());
        }
        JSONObject definition = workflow.getDefinition();
        JSONArray nodes = definition == null ? null : definition.getJSONArray("nodes");
        if (nodes != null && !nodes.isEmpty()) {
            String startNode = definition.getString("startNode");
            if (startNode == null || startNode.isBlank()) {
                return EntrySteps.INVALID;
            }
            Map<String, JSONObject> nodesById = new LinkedHashMap<>();
            for (int i = 0; i < nodes.size(); i++) {
                JSONObject node = nodes.getJSONObject(i);
                String id = node == null ? null : node.getString("id");
                if (id != null && !id.isBlank()) {
                    nodesById.put(id, node);
                }
            }
            String trimmedStart = startNode.trim();
            if (!nodesById.containsKey(trimmedStart)) {
                return EntrySteps.INVALID;
            }
            Map<String, WorkflowStep> byNodeId = new HashMap<>();
            if (steps != null) {
                for (WorkflowStep step : steps) {
                    if (step.getNodeId() != null && !step.getNodeId().isBlank()) {
                        byNodeId.put(step.getNodeId(), step);
                    }
                }
            }
            return new EntrySteps(true, reachableEntrySteps(trimmedStart, definition, nodesById, byNodeId));
        }
        if (steps == null || steps.isEmpty()) {
            return new EntrySteps(true, List.of());
        }
        WorkflowStep first = steps.stream()
                .filter(step -> step.getStepNo() != null && !isControlStep(step))
                .min(Comparator.comparingInt(WorkflowStep::getStepNo))
                .orElse(null);
        return new EntrySteps(true, first == null ? List.of() : List.of(first));
    }

    private static List<WorkflowStep> reachableEntrySteps(
            String startNode,
            JSONObject definition,
            Map<String, JSONObject> nodesById,
            Map<String, WorkflowStep> byNodeId) {
        JSONObject startDef = nodesById.get(startNode);
        WorkflowStep startStep = byNodeId.get(startNode);
        if (!isWaitNode(startDef, startStep)) {
            return startStep == null ? List.of() : List.of(startStep);
        }
        JSONArray transitions = definition.getJSONArray("transitions");
        if (transitions == null || transitions.isEmpty()) {
            return List.of();
        }
        var queue = new ArrayDeque<String>();
        Set<String> visited = new HashSet<>();
        List<WorkflowStep> entrySteps = new ArrayList<>();
        queue.add(startNode);
        visited.add(startNode);
        while (!queue.isEmpty()) {
            String current = queue.poll();
            for (String next : nextAfterWait(current, transitions)) {
                if (!visited.add(next)) continue;
                JSONObject nextDef = nodesById.get(next);
                if (nextDef == null) continue;
                WorkflowStep candidate = byNodeId.get(next);
                if (isWaitNode(nextDef, candidate)) {
                    queue.add(next);
                } else if (candidate != null) {
                    entrySteps.add(candidate);
                }
            }
        }
        return List.copyOf(entrySteps);
    }

    /**
     * Mirrors Praxis wait-node routing: wait nodes always finish with outcome {@code approved}
     * and output {@code []}, taking unconditional compatible transitions or else default ones.
     */
    private static List<String> nextAfterWait(String fromNode, JSONArray transitions) {
        List<String> unconditional = new ArrayList<>();
        List<String> defaults = new ArrayList<>();
        for (int i = 0; i < transitions.size(); i++) {
            JSONObject edge = transitions.getJSONObject(i);
            if (edge == null || !fromNode.equals(edge.getString("from"))) continue;
            String outcome = edge.getString("outcome");
            if (!"completed".equals(outcome) && !"approved".equals(outcome)) continue;
            String to = edge.getString("to");
            if (to == null || to.isBlank()) continue;
            boolean isDefault = Boolean.TRUE.equals(edge.getBoolean("isDefault"));
            boolean hasGuard = edge.get("guard") != null;
            if (!isDefault && !hasGuard) {
                unconditional.add(to);
            } else if (isDefault) {
                defaults.add(to);
            }
        }
        return !unconditional.isEmpty() ? unconditional : defaults;
    }

    private static boolean isWaitNode(JSONObject node, WorkflowStep step) {
        if (node != null && node.getJSONObject("wait") != null) return true;
        return step != null && isControlStep(step);
    }

    private static boolean isControlStep(WorkflowStep step) {
        return CONTROL_ACTION.equals(step.getActionId());
    }

    private static String formatRefusal(Workflow workflow, WorkflowStep entryStep, String locale) {
        GovernancePanelCopy copy = GovernancePanelCopy.of(locale);
        String workflowName = workflow == null ? ""
                : workflow.getName() != null && !workflow.getName().isBlank() ? workflow.getName()
                : workflow.getId() != null ? workflow.getId() : "";
        String roleCode = entryStep == null ? null : entryStep.getRoleCode();
        if (roleCode != null && !roleCode.isBlank()) {
            String trimmed = roleCode.trim();
            String roleLabel = DomainMemberPolicy.ROLE_NAME.equalsIgnoreCase(trimmed)
                    ? DomainMemberPolicy.domainWideDisplayName(copy)
                    : trimmed;
            return copy.format("authorization.workflowStartForbiddenRole",
                    Map.of("workflow", workflowName, "role", roleLabel));
        }
        return copy.format("authorization.workflowStartForbidden", Map.of("workflow", workflowName));
    }
}
