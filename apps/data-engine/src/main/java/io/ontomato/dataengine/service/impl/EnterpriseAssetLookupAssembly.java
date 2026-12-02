package io.ontomato.dataengine.service.impl;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import io.ontomato.dataengine.dao.AssetLookupPolicy;

/** Enterprise runs ActionDao and MetricViewDao lookups without an information_schema check. */
@Configuration
public class EnterpriseAssetLookupAssembly {

    @Bean
    public AssetLookupPolicy assetLookupPolicy() {
        return (jdbc, tableName) -> true;
    }
}
