package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Data
@Schema(description = "System position")
public class SysPost implements Entity {

    @Schema(description = "Position ID", example = "post_001")
    private String id;

    @Schema(description = "Position name", example = "Finance Specialist")
    private String postName;

    @Schema(description = "Position type: 1: API 2: Data")
    private Integer postType;

    @Schema(description = "Built-in full-data policy flag for this domain, set only during domain creation")
    private Integer fullData;

    @Schema(description = "Position description", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String postDesc;

    @Schema(description = "Sort order")
    private Integer sort;

    @Schema(description = "Parent position ID, null or empty string for a top-level position", example = "post_000")
    private String parentId;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Last updated at")
    private Date modifyTime;
    
    @Schema(description = "domainId")
    private String domainId;
}
