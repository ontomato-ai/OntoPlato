package io.ontomato.dataengine.controller.sys;

import java.util.List;
import java.util.Set;

import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.controller.bean.IdVo;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.bean.PageCdt;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementOperations.Access;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.util.SystemUtils;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;

@Tag(name = "Role Management")
@RestController
@RequestMapping("/role")
@RequiredArgsConstructor
public class RoleController {

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        static final String READ = io.ontomato.dataengine.controller.GovernanceDirectoryController.ROLES_READ;
        static final String MEMBERS_READ = "roles.members.read";
        static final String SAVE = "roles.save";
        static final String DELETE = "roles.delete";
        static final String MEMBERS_REPLACE = "roles.members.replace";

        @Override
        public List<ManagementOperations.Operation> managementOperations() {
            return List.of(
                    new ManagementOperations.Operation(MEMBERS_READ, "View role members", Access.READ),
                    new ManagementOperations.Operation(SAVE, "Manage roles", Access.CHANGE),
                    new ManagementOperations.Operation(DELETE, "Delete roles", Access.CHANGE),
                    new ManagementOperations.Operation(MEMBERS_REPLACE, "Replace role members", Access.CHANGE));
        }
    }

    /**
     * Add a user-role relationship
     */
    public static record SaveRoleUserRltRequest(String roleId, Set<String> userIds) {}

    public static record SaveRolePostRltRequest(String roleId, Set<String> postIds) {}

    final RoleSvc roleSvc;

    @Operation(summary = "Save or update role information")
    @ManagementEndpoint(Operations.SAVE)
    @PostMapping("/saveOrUpdate")
    public R<String> saveOrUpdate(HttpServletRequest request, HttpServletResponse response, @RequestBody SysRole role) {
    	User user = SystemUtils.getCurUser();
    	role.setDomainId(user.getDomainId());
        String id = roleSvc.saveOrUpdate(role);
        return R.ok(id);
    }

    @Operation(summary = "Delete role information by ID")
    @ManagementEndpoint(Operations.DELETE)
    @PostMapping("/deleteById")
    public R<Boolean> deleteById(HttpServletRequest request, HttpServletResponse response, @RequestBody IdVo roleId) {
    	User user = SystemUtils.getCurUser();
        roleSvc.deleteById(roleId.getId(), user.getDomainId());
        return R.ok(true);
    }

    @Operation(summary = "Query role information by page")
    @ManagementEndpoint(Operations.READ)
    @PostMapping("/getRoleInfoPage")
    public R<Page<SysRole>> getRoleInfoPage(HttpServletRequest request, HttpServletResponse response,
            @RequestBody PageCdt<String> cdt) {
    	User user = SystemUtils.getCurUser();
        Page<SysRole> rs = roleSvc.getRolePage(cdt.getPageNum(), cdt.getPageSize(), cdt.getCdt(), user.getDomainId());
        return R.ok(rs);
    }

    @Operation(summary = "Assign users to a role")
    @ManagementEndpoint(Operations.MEMBERS_REPLACE)
    @PostMapping("/addRoleUserRlt")
    public R<Boolean> addRoleUserRlt(HttpServletRequest request, HttpServletResponse response,
            @RequestBody SaveRoleUserRltRequest bean) {
    	User user = SystemUtils.getCurUser();
        roleSvc.replaceRoleUserRlt(bean.roleId, bean.userIds, user.getDomainId());
        return R.ok(true);
    }

    @Operation(summary = "Query the users under a role")
    @ManagementEndpoint(Operations.MEMBERS_READ)
    @PostMapping("/getRoleUsers")
    public R<List<SysRoleUserRlt>> getRoleUsers(HttpServletRequest request, HttpServletResponse response,
            @RequestBody IdVo roleId) {
    	User user = SystemUtils.getCurUser();
        List<SysRoleUserRlt> r = roleSvc.getRoleUsers(roleId.getId(), user.getDomainId());
        return R.ok(r);
    }

    @Operation(summary = "Query the position information under a role")
    @ManagementEndpoint(Operations.READ)
    @PostMapping("/getRolePosts")
    public R<List<SysRolePostRlt>> getRolePosts(HttpServletRequest request, HttpServletResponse response,
            @RequestBody IdVo roleId) {
    	User user = SystemUtils.getCurUser();
        List<SysRolePostRlt> r = roleSvc.getRolePosts(roleId.getId(), user.getDomainId());
        return R.ok(r);
    }

    @Operation(summary = "Assign positions to a role")
    @ManagementEndpoint(Operations.SAVE)
    @PostMapping("/addRolePostRlt")
    public R<Boolean> addRolePostRlt(HttpServletRequest request, HttpServletResponse response,
            @RequestBody SaveRolePostRltRequest bean) {
    	User user = SystemUtils.getCurUser();
        roleSvc.replaceRolePostRlt(bean.roleId, bean.postIds, user.getDomainId());
        return R.ok(true);
    }

}
