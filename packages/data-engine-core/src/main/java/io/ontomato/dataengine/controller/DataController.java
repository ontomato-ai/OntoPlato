package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import java.util.List;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.ResponseBody;
import org.springframework.web.bind.annotation.RestController;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.service.DataAdapterQueryContexts;
import io.ontomato.dataengine.service.DataService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;

import lombok.extern.slf4j.Slf4j;

@Slf4j
@RestController
@Owned
public class DataController {
    private final AgentExecutionScope agentExecutionScope;

    public DataController(AgentExecutionScope agentExecutionScope) {
        this.agentExecutionScope = agentExecutionScope;
    }

	
	@Autowired
    private SaTokenIdentityService identityService;
	
	@Autowired
    private DataService dataService;

	@Autowired(required = false)
	private DataAdapterQueryContexts adapterQueryContexts;
	
	@GetMapping("/data/instanceGraph/summary")
	public JSONObject instanceGraphSummary(HttpServletRequest request) {
		return instanceGraph("summary", new JSONObject(), request);
	}






	
	private JSONObject instanceGraph(String operation, JSONObject parameters, HttpServletRequest request) {
		var user = SystemUtils.getCurUser();
		var permission = identityService.getCurrentUserDataPermission();
		ExecutionTarget target = executionTarget(request, user, permission);
		AdapterQueryContext queryContext = queryContext(user, target);
		return queryContext != null
				? dataService.queryInstanceGraph(operation, parameters, permission, user.getDomainId(), target, queryContext)
				: dataService.queryInstanceGraph(operation, parameters, permission, user.getDomainId(), target);
	}

	@PostMapping("/data/queryInfoByNode")
    @ResponseBody
    public JSONObject queryInfoByNode(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param, HttpServletRequest executionRequest) {
		UserDataPermission curUserDataPermission = identityService.getCurrentUserDataPermission();
		User user = SystemUtils.getCurUser();
		ExecutionTarget target = requireClassScope(executionRequest, user, curUserDataPermission, param == null ? null : param.getString("class"));
		AdapterQueryContext queryContext = queryContext(user, target);
		return queryContext != null
				? dataService.queryInfoByNode(param, lang, curUserDataPermission, user.getDomainId(), queryContext)
				: dataService.queryInfoByNode(param, lang, curUserDataPermission, user.getDomainId());
	}

	/**Perform a full-text search on all classes
	 * @param param
	 * @return
	 */
	@PostMapping("/data/fulltextsearch")
	@ResponseBody
	public JSONObject fullTextSearch(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param, HttpServletRequest executionRequest) {
		UserDataPermission curUserDataPermission = identityService.getCurrentUserDataPermission();
		User user = SystemUtils.getCurUser();
		// Whole-domain search cannot run under a class-scoped agent turn.
		ExecutionTarget target = executionTarget(executionRequest, user, curUserDataPermission);
		target.requireClasses(List.of());
		AdapterQueryContext queryContext = queryContext(user, target);
		JSONObject searchResult = queryContext != null
				? dataService.fullTextSearch(param, lang, curUserDataPermission, user.getDomainId(), queryContext)
				: dataService.fullTextSearch(param, lang, curUserDataPermission, user.getDomainId());
		return searchResult;
	}

	@GetMapping("/data/getclassandcount")
	@ResponseBody
	public JSONObject getClassAndCount(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, HttpServletRequest executionRequest) {
		UserDataPermission curUserDataPermission = identityService.getCurrentUserDataPermission();
		User user = SystemUtils.getCurUser();
		// Whole-domain class counts cannot run under a class-scoped agent turn.
		ExecutionTarget target = executionTarget(executionRequest, user, curUserDataPermission);
		target.requireClasses(List.of());
		AdapterQueryContext queryContext = queryContext(user, target);
		JSONObject searchResult = queryContext != null
				? dataService.getClassAndCount(lang, curUserDataPermission, user.getDomainId(), queryContext)
				: dataService.getClassAndCount(lang, curUserDataPermission, user.getDomainId());
		return searchResult;
	}

	@PostMapping("/data/getclassdatabypage")
	@ResponseBody
	public JSONObject getClassDataByPage(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param, HttpServletRequest executionRequest) {
		UserDataPermission curUserDataPermission = identityService.getCurrentUserDataPermission();
		User user = SystemUtils.getCurUser();
		ExecutionTarget target = requireClassScope(executionRequest, user, curUserDataPermission, param == null ? null : param.getString("classname"));
		AdapterQueryContext queryContext = queryContext(user, target);
		JSONObject searchResult = queryContext != null
				? dataService.getClassDataByPage(param, lang, curUserDataPermission, user.getDomainId(), queryContext)
				: dataService.getClassDataByPage(param, lang, curUserDataPermission, user.getDomainId());
		return searchResult;
	}
	
	@PostMapping("/data/getWholeClassDataByPage")
	@ResponseBody
	public JSONObject getWholeClassDataByPage(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param, HttpServletRequest executionRequest) {
		UserDataPermission curUserDataPermission = identityService.getCurrentUserDataPermission();
		User user = SystemUtils.getCurUser();
		ExecutionTarget target = requireClassScope(executionRequest, user, curUserDataPermission, param == null ? null : param.getString("classname"));
		AdapterQueryContext queryContext = queryContext(user, target);
		JSONObject searchResult = queryContext != null
				? dataService.getWholeClassDataByPage(param, lang, curUserDataPermission, user.getDomainId(), queryContext)
				: dataService.getWholeClassDataByPage(param, lang, curUserDataPermission, user.getDomainId());
		return searchResult;
	}
	
	@PostMapping("/data/queryDistinctAttrValue")
	@ResponseBody
	public JSONObject queryDistinctAttrValue(@RequestBody JSONObject param, HttpServletRequest executionRequest) {
		UserDataPermission curUserDataPermission = identityService.getCurrentUserDataPermission();
		User user = SystemUtils.getCurUser();
		// Enforce caller class scope before the try block so 403 refusals propagate as HTTP errors.
		ExecutionTarget target = requireClassScope(executionRequest, user, curUserDataPermission, param == null ? null : param.getString("className"));
		AdapterQueryContext queryContext = queryContext(user, target);
		JSONObject ret = new JSONObject();
		try {
			String className = param.getString("className");
			String attrName = param.getString("attrName");
			String query = param.getString("query");
			List<String> values = queryContext != null
					? dataService.queryDistinctAttrValue(className, attrName, query, curUserDataPermission, user.getDomainId(), queryContext)
					: dataService.queryDistinctAttrValue(className, attrName, query, curUserDataPermission, user.getDomainId());
			ret.put("data", values);
			ret.put("success", true);
		} catch (DataAdapterUpstreamAuthException auth) {
			throw auth;
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	private AdapterQueryContext queryContext(User user, ExecutionTarget target) {
		return adapterQueryContexts == null ? null : adapterQueryContexts.fromUser(user, target, null);
	}

	private ExecutionTarget executionTarget(HttpServletRequest executionRequest, User user, UserDataPermission permission) {
		return agentExecutionScope.target(executionRequest, user, permission, ExecutionTarget.LIVE);
	}

	private ExecutionTarget requireClassScope(HttpServletRequest executionRequest, User user, UserDataPermission permission, String className) {
		ExecutionTarget target = executionTarget(executionRequest, user, permission);
		if (!target.testing() && target.classNames().isEmpty()) {
			return target;
		}
		target.requireClasses(className == null || className.isBlank() ? List.of() : List.of(className));
		return target;
	}

}
