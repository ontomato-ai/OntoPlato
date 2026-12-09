package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * A derived user attribute: its values are read from an ontology class instead of being stored per member.
 * The member's value is the {@code valueField} of every record of {@code className} whose {@code matchField}
 * equals the member's account field {@code accountField}, compared as {@code matchMode} says.
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_permission_attr_source", description = "User attributes derived from an ontology class")
public class SysPermissionAttrSource implements Entity {

    @Schema(description = "ID")
    private String id;

    @Schema(description = "Domain ID")
    private String domainId;

    @Schema(description = "Attribute name")
    private String attrName;

    @Schema(description = "Source class name")
    private String className;

    @Schema(description = "Source class field matched against the account field")
    private String matchField;

    @Schema(description = "Account field of the member")
    private String accountField;

    @Schema(description = "Source class field holding the attribute values")
    private String valueField;

    @Schema(description = "How the match field is compared with the account field: exact or ignoreCase")
    private String matchMode;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Updated at")
    private Date modifyTime;
}
