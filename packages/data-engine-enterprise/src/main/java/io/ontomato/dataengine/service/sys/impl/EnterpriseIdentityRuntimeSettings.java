package io.ontomato.dataengine.service.sys.impl;

import org.springframework.stereotype.Component;

import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.service.IdentityRuntimeSettings;

import lombok.RequiredArgsConstructor;

@Component
@RequiredArgsConstructor
public class EnterpriseIdentityRuntimeSettings implements IdentityRuntimeSettings {

    final SSOProps ssoProps;

    @Override
    public Object ssoSettings() {
        return ssoProps;
    }
}
