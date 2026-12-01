package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_org_role_grant", description = "Organization role grant")
public class SysOrgRoleGrant implements Entity {

    /** Recipient: the members of one organization, not of its descendants. */
    public static final String ORGANIZATION = "organization";
    /** Recipient: the members of one organization and of all its descendants. */
    public static final String SUBTREE = "subtree";
    /** Recipient: the current holders of one position. */
    public static final String POSITION = "position";

    @Schema(description = "ID")
    private String id;

    @Schema(description = "Domain ID")
    private String domainId;

    @Schema(description = "Recipient type: organization, subtree or position")
    private String grantType;

    @Schema(description = "Recipient organization or position ID")
    private String sourceId;

    @Schema(description = "Role ID")
    private String roleId;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Updated at")
    private Date modifyTime;
}
