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
@Schema(name = "sys_org_position", description = "Organization position")
public class SysOrgPosition implements Entity {

    @Schema(description = "ID")
    private String id;

    @Schema(description = "Domain ID")
    private String domainId;

    @Schema(description = "Organization ID")
    private String orgId;

    @Schema(description = "Position name")
    private String name;

    @Schema(description = "Position description", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String description;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Updated at")
    private Date modifyTime;
}
