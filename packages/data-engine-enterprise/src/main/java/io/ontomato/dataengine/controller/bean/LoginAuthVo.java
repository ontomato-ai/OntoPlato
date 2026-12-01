package io.ontomato.dataengine.controller.bean;

import com.fasterxml.jackson.annotation.JsonProperty;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(name = "Login authentication request Vo")
@Data
public class LoginAuthVo {

//    @NotBlank(message = "account must not be empty")
    @JsonProperty(value = "loginCode")
    @Schema(name = "loginCode", description = "Username")
    private String loginCode;

//    @NotBlank(message = "password must not be empty")
    @Schema(description = "Password")
    private String password;

    private String domainId;

    @Schema(description = "Captcha") // not implemented
    private String captcha;
}
