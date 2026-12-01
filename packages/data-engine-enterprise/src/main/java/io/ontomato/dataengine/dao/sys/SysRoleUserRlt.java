package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * User role entity
 *
 * @author felix
 * @date 2023/03/06
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_role_user_rlt", description = "User role relation entity")
public class SysRoleUserRlt implements Entity {

    @Schema(description = "id")
    private String id;
    @Schema(description = "User ID")
    private String userId;
    @Schema(description = "Role ID")
    private String roleId;
    @Schema(description = "Created at")
    private Date createTime;
    @Schema(description = "Updated at")
    private Date modifyTime;

}
