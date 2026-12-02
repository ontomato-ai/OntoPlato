package io.ontomato.dataengine.service.sys;

import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;

import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;

public interface RoleSvc {

    List<SysRole> getRolesByName(Collection<String> roleNames, String domainId);

    /**
     * Get role list
     * 
     * @param pageNum
     * @param pageSize
     * @param like
     *            name filter
     * @return
     */
    Page<SysRole> getRolePage(Integer pageNum, Integer pageSize, String like, String domainId);

    /**
     * Get user roles
     * 
     * @param userId
     * @return
     */


    /**
     * Get the roles of the user
     * 
     * @param userIds
     * @return
     */
    Map<String, List<SysRole>> getUserRoles(Set<String> userIds, String domainId);

    /**
     * Save or update
     * 
     * @param role
     * @return
     */
    String saveOrUpdate(SysRole role);

    boolean hasRoleNameConflict(String domainId, String roleId, String roleName);

    /** Restores the complete mapped role set within the caller's transaction. */
    void restoreRoles(String domainId, List<SysRole> roles);

    /** Restores and validates the complete role-policy set after old links are removed and policies are saved. */
    void restoreRolePosts(String domainId, List<SysRolePostRlt> links);

    /** Restores and validates the complete explicit role-member set after old links are removed and members are mapped. */
    void restoreRoleUsers(String domainId, List<SysRoleUserRlt> links);

    /**
     * 
     * @param roleId
     * @return
     */
    List<SysRoleUserRlt> getRoleUsers(String roleId, String domainId);

    /**
     * 
     * @param roleId
     * @param userIds
     */
    void replaceRoleUserRlt(String roleId, Set<String> userIds, String domainId);

    /**
     * 
     * @param userId
     * @param roleIds
     */
    void addUserRolesRlt(String userId, Collection<String> roleIds, String domainId);

    void validateRoleIds(Collection<String> roleIds, String domainId);

    /**
     * Delete a role. The default role cannot be deleted
     * 
     * @param userIds
     */
    void deleteById(String roleId, String domainId);

    /**
     * Delete the relation between users and roles.
     * 
     * @param userIds
     */
    void deleteUserRoleByUserIds(Set<String> userIds, String domainId);

    /**
     * Get the positions owned by the current role
     * 
     * @param roleId
     * @return
     */
    List<SysRolePostRlt> getRolePosts(String roleId, String domainId);

    /**
     * Replace the role's position information
     * 
     * @param roleId
     * @param postIds
     */
    void replaceRolePostRlt(String roleId, Set<String> postIds, String domainId);

    /**
     * Add position information for the role
     * 
     * @param roleId
     * @param postIds
     */
    void addRolePostRlt(String roleId, Set<String> postIds, String domainId);

    /**
     * Clear the position information under the role
     * 
     * @param roleId
     */
    void deleteRolePostRlt(String roleId, String domainId);

}
