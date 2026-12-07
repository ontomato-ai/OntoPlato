package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.core.bean.User;

/** A system-owned Action implementation, reached only after ordinary Action admission. */
public interface NativeActionExecutor {
    boolean supports(Action action);
    Object execute(Action action, JSONObject parameters, User user, ExecutionTarget target, String workflowRunId) throws Exception;
}
