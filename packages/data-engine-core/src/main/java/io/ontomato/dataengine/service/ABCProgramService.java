package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONArray;
import io.ontomato.dataengine.bean.abcHarness.ABCHarnessProgram;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

public interface ABCProgramService {
	/** Returns {rows, PythonExecuteResult}, like the read-function variant; the result carries the run's partial-query status. */
	public Object[] execute(String sessionId, ABCHarnessProgram program, String userId, UserDataPermission curUserDataPermission, String lang, int timeoutMinutes, String domainId) throws Exception;
	
	public Object[] execute(String sessionId, Function function, String userId, UserDataPermission curUserDataPermission, String sandboxId, String lang, int timeoutMinutes, String domainId) throws Exception;

    /** Execution facts supplied by the trusted caller, outside business parameters. */
    record ExecutionContext(java.util.UUID executionId, com.alibaba.fastjson2.JSONObject identity,
            ExecutionTarget target, ActionRuntimeGrant action, ActionCallerCredential callerCredential,
            java.util.List<ActionExecutionFiles.UploadedFile> uploadedFiles) {
        public ExecutionContext {
            callerCredential = callerCredential == null ? ActionCallerCredential.none() : callerCredential;
            uploadedFiles = uploadedFiles == null ? java.util.List.of() : java.util.List.copyOf(uploadedFiles);
        }
        public ExecutionContext(java.util.UUID executionId, com.alibaba.fastjson2.JSONObject identity,
                ExecutionTarget target, ActionRuntimeGrant action, ActionCallerCredential callerCredential) {
            this(executionId, identity, target, action, callerCredential, java.util.List.of());
        }
        public ExecutionContext(java.util.UUID executionId, com.alibaba.fastjson2.JSONObject identity,
                ExecutionTarget target, ActionRuntimeGrant action) {
            this(executionId, identity, target, action, ActionCallerCredential.none(), java.util.List.of());
        }
        public ExecutionContext(java.util.UUID executionId, com.alibaba.fastjson2.JSONObject identity,
                ExecutionTarget target) {
            this(executionId, identity, target, null, ActionCallerCredential.none(), java.util.List.of());
        }
        public String callerToken() {
            return callerCredential.token();
        }
        public String callerApiKey() {
            return callerCredential.apiKey();
        }
    }

    /** Preserve durable admission and the caller-established identity in one execution context. */
    public Object[] execute(String sessionId, Function function, String userId, UserDataPermission permission,
        String sandboxId, String lang, int timeoutMinutes, String domainId, ExecutionContext context) throws Exception;
	
	public JSONArray parsePythonReturn(String pythonOutput, String errorMessage) throws Exception;

}
