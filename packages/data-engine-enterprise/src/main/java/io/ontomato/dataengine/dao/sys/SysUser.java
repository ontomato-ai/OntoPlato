package io.ontomato.dataengine.dao.sys;

import java.util.Date;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
@Schema(name = "sys_user", description = "User information")
public class SysUser implements Entity {

    @Schema(description = "User ID")
    private String id;
    @Schema(description = "Account")
    private String loginCode;
    @Schema(description = "Name")
    private String userName;
    @Schema(description = "Mobile number")
    private String mobileNumber;
    @Schema(description = "Email")
    private String email;
    @Schema(description = "Password")
    private String loginPasswd;
    @Schema(description = "User source")
    private String userOrigin;
    /** IM address */
    @Schema(description = "IM address")
    private String imsAdress;
    @Schema(description = "Remark", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String notes;
    @Schema(description = "Delete flag: 0=deleted, 1=not deleted", example = "1")
    private Integer active;
    @Schema(description = "Disable flag: 0=disabled, 1=enabled", example = "1")
    private Integer enable;
    @Schema(description = "Created at")
    private Date createTime;
    @Schema(description = "Updated at")
    private Date modifyTime;

}
