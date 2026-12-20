package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.config.BaseControllerAdvice;
import java.util.Map;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions.Denied;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestControllerAdvice;

@RestControllerAdvice(assignableTypes = {MetricViewController.class, FunctionController.class})
public class CapabilityDefinitionErrors {
    @ExceptionHandler(Denied.class)
    @ResponseStatus(HttpStatus.FORBIDDEN)
    public Map<String, Object> denied(Denied error) {
        return BaseControllerAdvice.platformRefusalBody(error);
    }
}
