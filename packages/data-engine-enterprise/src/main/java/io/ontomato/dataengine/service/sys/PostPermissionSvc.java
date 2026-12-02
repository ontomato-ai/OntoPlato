package io.ontomato.dataengine.service.sys;

import java.util.List;

import io.ontomato.dataengine.dao.sys.SysDataPermission;

public interface PostPermissionSvc {
    List<SysDataPermission> getAllDataPermissionByPostId(String postId, String domainId);

    String saveOrUpdateDataPermission(SysDataPermission dataPermission, String domainId);

    /** Inserts a mapped rule after replacement deletes the old rules, within the caller's transaction. */
    String restoreDataPermission(SysDataPermission dataPermission, String domainId);

    void deleteDataPermissionByPost(String postId, String domainId);

    void deleteDataPermissionById(String dataPermissionId, String domainId);
}
