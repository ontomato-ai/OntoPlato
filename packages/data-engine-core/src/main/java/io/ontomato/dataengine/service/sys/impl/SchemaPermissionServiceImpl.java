package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.CSysDataPermission;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.service.SchemaImportAuthorization;

@Service
public class SchemaPermissionServiceImpl {

	@Autowired
	private SysRoleUserRltDao roleUserRltDao;

	@Autowired
	private SysRolePostRltDao rolePostRltDao;

	@Autowired
	private SysDataPermissionDao dataPermissionDao;

	@Autowired
	private SysPostDao postDao;

	public SchemaImportAuthorization prepareImport(User user) {
		List<String> dataPostIds = getDataPostIdsByUser(user);
		java.util.Set<String> fullDataIds = fullDataPostIds(dataPostIds);
		List<String> editablePostIds = dataPostIds.stream()
				.filter(id -> !fullDataIds.contains(id))
				.toList();
		if (!editablePostIds.isEmpty()) {
		    dataPermissionDao.deleteByCdt(CSysDataPermission.builder().postIds(editablePostIds).build());
		}
		List<String> grantTargets = !dataPostIds.isEmpty() && fullDataIds.contains(dataPostIds.getFirst())
				? List.of()
				: editablePostIds;
		return new SchemaImportAuthorization(grantTargets);
	}

	public void grantImport(SchemaImportAuthorization authorization, List<Map<String, Object>> classDefs) {
		List<String> dataPostIds = authorization.postIds();
		// Create full-attribute data permissions of all imported object classes for this user
			List<SysDataPermission> dataPermissions = new ArrayList<SysDataPermission>();
			for (String postId : dataPostIds) {
			    for (Map<String, Object> classDef : classDefs) {
			        String className = (String) classDef.get("className");
			        JSONObject permission = new JSONObject();
			        List<Map<String, Object>> attrs = (List<Map<String, Object>>) classDef.get("attrs");
			        if (attrs != null) {
			            for (Map<String, Object> attr : attrs) {
			                if (attr.get("enable") == null || (Boolean) attr.get("enable")) {
			                    permission.put((String) attr.get("name"), 1);
			                }
			            }
			        }
			        SysDataPermission sdp = new SysDataPermission();
			        sdp.setPostId(postId);
			        sdp.setDataType(2);
			        sdp.setClassName(className);
			        sdp.setPermission(permission.toJSONString());
			        dataPermissions.add(sdp);
			    }
			    break;
			}
			if (!dataPermissions.isEmpty()) {
			    dataPermissionDao.insertBatch(dataPermissions);
			}
		
	}

	private List<String> getDataPostIdsByUser(User user) {
		List<String> dataPostIds = new ArrayList<String>();
	    List<SysRoleUserRlt> roleUserRlts = roleUserRltDao.queryList(CSysRoleUserRlt.builder().userId(user.getId()).build());
	    if (!roleUserRlts.isEmpty()) {
	        List<String> roleIds = roleUserRlts.stream()
	                .map(SysRoleUserRlt::getRoleId).filter(Objects::nonNull).distinct().toList();
	        if (!roleIds.isEmpty()) {
	            List<SysRolePostRlt> rolePostRlts = rolePostRltDao.queryList(CSysRolePostRlt.builder().postType(PolicyTypes.BUSINESS_DATA).roleIds(roleIds).build());
	            dataPostIds = rolePostRlts.stream()
	                    .map(SysRolePostRlt::getPostId).filter(Objects::nonNull).distinct().toList();
	        }
	    }
	    return dataPostIds;
	}

	private java.util.Set<String> fullDataPostIds(List<String> postIds) {
		if (postIds.isEmpty()) {
			return java.util.Set.of();
		}
		return postDao.getByIds(postIds).stream()
				.filter(post -> PolicyTypes.isFullData(post.getPostType(), post.getFullData()))
				.map(SysPost::getId)
				.collect(java.util.stream.Collectors.toSet());
	}
}
