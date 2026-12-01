package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Data
@Schema(name = "sys_role", description = "Role entity class Business Object")
public class SysRole implements Entity {

    @Schema(description = "Role ID")
    private String id;
    @Schema(description = "Role name")
    private String roleName;
    @Schema(description = "Role type: 0=regular role; 1=admin role")
    private Integer roleType;
    @Schema(description = "Role description", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String roleDesc;
    @Schema(description = "Created at")
    private Date createTime;
    @Schema(description = "Updated at")
    private Date modifyTime;
    @Schema(description = "domainId")
    private String domainId;

}
