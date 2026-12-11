package io.ontomato.dataengine.config;

import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;

import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.bind.annotation.ExceptionHandler;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;

import cn.dev33.satoken.exception.NotPermissionException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Order(Ordered.HIGHEST_PRECEDENCE)
@ControllerAdvice(basePackages = { "io.ontomato.dataengine" })
public class AuthExceptionHandler {

    @ExceptionHandler(NotPermissionException.class)
    public void notPermission(HttpServletRequest request, HttpServletResponse response, RuntimeException exception) {
        log.error(exception.getMessage(), exception);
        int stateCode = HttpStatus.FORBIDDEN.value();
        int realCode = HttpStatus.FORBIDDEN.value();
        String message = GovernanceRefusals.currentCopy().get("auth.error.forbidden");
        response.setCharacterEncoding(StandardCharsets.UTF_8.toString());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setStatus(stateCode);
        R<String> r = new R<>(false, realCode, message);
        try (PrintWriter pw = response.getWriter();) {
            pw.write(JSON.toJSONString(r));
            pw.flush();
        } catch (Exception e) {
            log.error(e.getMessage(), e);
        }
    }

}
