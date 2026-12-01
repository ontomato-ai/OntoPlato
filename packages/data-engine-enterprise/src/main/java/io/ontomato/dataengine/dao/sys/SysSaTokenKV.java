package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
@Schema(description = "Token cache store")
public class SysSaTokenKV implements Entity {

    @Schema(description = "ID")
    private String id;
    @Schema(description = "Value", maxLength = TableDesc.UNLIMITED_TEXT_LENGTH)
    private String val;
    @Schema(description = "Timeout")
    private Long timeout;

}
