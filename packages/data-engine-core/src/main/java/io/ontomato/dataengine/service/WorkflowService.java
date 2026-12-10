package io.ontomato.dataengine.service;

import java.util.List;
import java.util.Set;

import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowDirectoryEntry;

/** Reads and publishes workflows; publishing is what puts a version's grants in force. */
public interface WorkflowService {

    Workflow save(Workflow workflow);

    Workflow queryById(String id, String domainId);

    Workflow queryActiveById(String id, String domainId);

    Workflow queryRevisionById(String id, String domainId);

    List<Workflow> queryList(String status, String domainId);

    List<WorkflowDirectoryEntry> directoryEntries(String domainId, Set<String> ids);

    long count(String id, String status, String domainId);

    /**
     * Make the workflow's current steps effective: freeze them as a new version, write its grants, and
     * append the activation event.
     *
     * @throws IllegalArgumentException when a step names no role, no action, or an unknown action type
     */
    default Workflow activate(String id, String domainId, String principalId) {
        return activate(id, domainId, principalId, null);
    }

    Workflow activate(String id, String domainId, String principalId, String locale);

    /** Withdraw the grants this version activated, and append the deactivation event. */
    default Workflow deactivate(String id, String domainId, String principalId) {
        return deactivate(id, domainId, principalId, null);
    }

    Workflow deactivate(String id, String domainId, String principalId, String locale);

    default void delete(String id, String domainId) {
        delete(id, domainId, null);
    }

    void delete(String id, String domainId, String locale);

    /** Count active Praxis runs for this workflow, or null when Praxis is configured but unreachable. */
    default Integer countActiveRuns(String id, String domainId) {
        return 0;
    }
}
