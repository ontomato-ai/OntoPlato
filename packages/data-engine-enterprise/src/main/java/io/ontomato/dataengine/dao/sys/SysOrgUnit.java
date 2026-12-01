package io.ontomato.dataengine.dao.sys;

import java.util.Date;
import java.util.UUID;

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
@Schema(name = "sys_org_unit", description = "Organization unit")
public class SysOrgUnit implements Entity {

    @Schema(description = "ID")
    private String id;

    @Schema(description = "Domain ID")
    private String domainId;

    @Schema(description = "Parent organization ID")
    private String parentId;

    @Schema(description = "Organization name")
    private String name;

    /** Independent of both the database key and the unit's current place in the organization tree. */
    public static String newCode() {
        return "org-" + UUID.randomUUID();
    }

    @Schema(description = "Stable business code, unique in the domain", maxLength = 255)
    private String code;

    @Schema(description = "Organization description", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String description;

    @Schema(description = "Sort order")
    private Integer sort;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Updated at")
    private Date modifyTime;
}
