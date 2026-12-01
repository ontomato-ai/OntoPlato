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
@Schema(description = "Role-to-position relation entity")
public class SysRolePostRlt implements Entity {

    @Schema(description = "id")
    private String id;
    @Schema(description = "Role ID")
    private String roleId;
    @Schema(description = "Position id")
    private String postId;
    @Schema(description = "Position type, redundant field 1: api 2: menu 3: data")
    private Integer postType;
    @Schema(description = "Created at")
    private Date createTime;
    @Schema(description = "Updated at")
    private Date modifyTime;

}
