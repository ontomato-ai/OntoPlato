package io.ontomato.dataengine.service;

import java.util.List;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

public interface DataService {
	
	public JSONObject queryInstanceGraph(String operation, JSONObject request, UserDataPermission permission, String domainId, ExecutionTarget target);

	default JSONObject queryInstanceGraph(String operation, JSONObject request, UserDataPermission permission, String domainId,
			ExecutionTarget target, AdapterQueryContext queryContext) {
		return queryInstanceGraph(operation, request, permission, domainId, target);
	}
	
	public JSONObject queryInfoByNode(JSONObject node, String lang, UserDataPermission permission, String domainId);

	default JSONObject queryInfoByNode(JSONObject node, String lang, UserDataPermission permission, String domainId,
			AdapterQueryContext queryContext) {
		return queryInfoByNode(node, lang, permission, domainId);
	}

	public JSONObject fullTextSearch(JSONObject textSearch, String lang, UserDataPermission permission, String domainId);

	default JSONObject fullTextSearch(JSONObject textSearch, String lang, UserDataPermission permission, String domainId,
			AdapterQueryContext queryContext) {
		return fullTextSearch(textSearch, lang, permission, domainId);
	}

	public JSONObject getClassAndCount(String lang, UserDataPermission permission, String domainId);

	default JSONObject getClassAndCount(String lang, UserDataPermission permission, String domainId,
			AdapterQueryContext queryContext) {
		return getClassAndCount(lang, permission, domainId);
	}

	public JSONObject getClassDataByPage(JSONObject classSearch, String lang, UserDataPermission permission, String domainId);

	default JSONObject getClassDataByPage(JSONObject classSearch, String lang, UserDataPermission permission, String domainId,
			AdapterQueryContext queryContext) {
		return getClassDataByPage(classSearch, lang, permission, domainId);
	}
	
	public JSONObject getWholeClassDataByPage(JSONObject classSearch, String lang, UserDataPermission permission, String domainId);

	default JSONObject getWholeClassDataByPage(JSONObject classSearch, String lang, UserDataPermission permission, String domainId,
			AdapterQueryContext queryContext) {
		return getWholeClassDataByPage(classSearch, lang, permission, domainId);
	}
	
	public List<String> queryDistinctAttrValue(String className, String attrName, String query, UserDataPermission permission, String domainId) throws Exception;

	default List<String> queryDistinctAttrValue(String className, String attrName, String query, UserDataPermission permission,
			String domainId, AdapterQueryContext queryContext) throws Exception {
		return queryDistinctAttrValue(className, attrName, query, permission, domainId);
	}

}
