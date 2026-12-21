package io.ontomato.dataengine.controller.bean;

import com.fasterxml.jackson.annotation.JsonProperty;

import io.swagger.v3.oas.annotations.media.Schema;
import io.ontomato.dataengine.service.sys.impl.LoginChallenge.Envelope;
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
    private String newPassword;
    private Envelope envelope;

    private String captchaId;
    @Schema(description = "Answer to the login verification image")
    private String captcha;
}
