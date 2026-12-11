package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import java.util.List;
import org.springframework.stereotype.Component;

/** Save permission shared by creation and changes to an existing definition. */
@Component
public final class ObjectSave implements ManagementOperations.Contributor {
    public static final String APPLICATION = "applications.save";
    public static final String PANEL = "panels.save";
    public static final String PROJECTION = "projections.save";
    public static final String COMPONENT = "components.save";
    public static final String AGENT = "agents.save";
    public static final String METRIC = "metrics.save";
    public static final String READ_FUNCTION = "functions.read.save";
    public static final String WRITE_FUNCTION = "functions.write.save";
    public static final String ACTION = "actions.save";
    public static final String WORKFLOW = "workflow.save";
    public static final String TRIGGER = "trigger.save";

    public static Management request(Kind kind) {
        return new Management(switch (kind) {
            case APPLICATION -> APPLICATION;
            case PANEL -> PANEL;
            case PROJECTION -> PROJECTION;
            case COMPONENT -> COMPONENT;
            case AGENT -> AGENT;
            case METRIC -> METRIC;
            case READ_FUNCTION -> READ_FUNCTION;
            case WRITE_FUNCTION -> WRITE_FUNCTION;
            case ACTION -> ACTION;
            case WORKFLOW -> WORKFLOW;
            case TRIGGER -> TRIGGER;
            case ENTRY, SKILL -> throw new IllegalArgumentException("No save permission for " + kind);
        });
    }

    @Override
    public List<ManagementOperations.Operation> managementOperations() {
        return List.of(
                operation(APPLICATION, "Save applications", "applications"),
                operation(PANEL, "Save panels", "product-assets"),
                operation(PROJECTION, "Save projections", "product-assets"),
                operation(COMPONENT, "Save components", "product-assets"),
                operation(AGENT, "Save agents", "capability-assets"),
                operation(METRIC, "Save metrics", "capability-assets"),
                operation(READ_FUNCTION, "Save read functions", "capability-assets"),
                operation(WRITE_FUNCTION, "Save write functions", "capability-assets"),
                operation(ACTION, "Save actions", "capability-assets"),
                operation(WORKFLOW, "Save workflows", "workflow"),
                operation(TRIGGER, "Save triggers", "trigger"));
    }

    private static ManagementOperations.Operation operation(String id, String label, String group) {
        return new ManagementOperations.Operation(id, label, ManagementOperations.Access.CHANGE, group);
    }
}
