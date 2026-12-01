package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Data
@Schema(description = "System data permission")
public class SysDataPermission implements Entity {

    @Schema(description = "API permission ID")
    private String id;

    @Schema(description = "Position ID")
    private String postId;

    @Schema(description = "Type: 1:row 2: field")
    private Integer dataType;

    @Schema(description = "Created at")
    private String className;

    @Schema(description = "Data permission item: when dataType==1 (row permission) it is a DSL condition JSON object (supporting and/or compound conditions, comparison conditions and parameterized subject attribute references); when dataType==2 (field permission) it is a field permission JSON object in the format {\"field name\": permission level (0=none|1=visible|2=group only)}", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String permission;

    @Schema(description = "Created at")
    private Date createTime;

    @Schema(description = "Updated at")
    private Date modifyTime;
}
