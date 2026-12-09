package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.core.bean.User;

/** A system-owned Action implementation, reached only after ordinary Action admission. */
public interface NativeActionExecutor {
    boolean supports(Action action);
    default Object executeAdmitted(Action action, JSONObject parameters, String lang, User user, ExecutionTarget target,
            io.ontomato.dataengine.service.authorization.AuthorizationService.ActionPath path) throws Exception {
        return executeAdmitted(action, parameters, user, target, path);
    }
    default Object executeAdmitted(Action action, JSONObject parameters, User user, ExecutionTarget target,
            io.ontomato.dataengine.service.authorization.AuthorizationService.ActionPath path) throws Exception {
        return execute(action, parameters, user, target,
            path instanceof io.ontomato.dataengine.service.authorization.AuthorizationService.WorkflowStep step ? step.runId() : null);
    }
    Object execute(Action action, JSONObject parameters, User user, ExecutionTarget target, String workflowRunId) throws Exception;
}
