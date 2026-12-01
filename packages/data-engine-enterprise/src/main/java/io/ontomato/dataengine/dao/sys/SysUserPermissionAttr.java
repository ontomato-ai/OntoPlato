package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_user_permission_attr", description = "User permission extended attributes")
public class SysUserPermissionAttr implements Entity {

    @Schema(description = "ID")
    private String id;

    @Schema(description = "Domain ID")
    private String domainId;

    @Schema(description = "User ID")
    private String userId;

    @Schema(description = "Attribute name")
    private String attrName;

    @Schema(description = "String value", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String attrValue;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Updated at")
    private Date modifyTime;
}
