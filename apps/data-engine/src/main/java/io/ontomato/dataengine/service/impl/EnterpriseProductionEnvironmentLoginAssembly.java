package io.ontomato.dataengine.service.impl;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import io.ontomato.dataengine.service.ProductionEnvironmentLoginPolicy;

/** Enterprise always runs the existing production-environment login. */
@Configuration
public class EnterpriseProductionEnvironmentLoginAssembly {

    @Bean
    public ProductionEnvironmentLoginPolicy productionEnvironmentLoginPolicy() {
        return configuredUser -> true;
    }
}
