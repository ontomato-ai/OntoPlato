package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.jdbc.core.JdbcTemplate;
import io.ontomato.dataengine.dao.AssetLookupPolicy;

class EnterpriseAssetLookupAssemblyTest {
    @Test
    void theEditionSuppliesItsLookupPolicy() {
        JdbcTemplate jdbc = org.mockito.Mockito.mock(JdbcTemplate.class);
        try (var context = new AnnotationConfigApplicationContext(EnterpriseAssetLookupAssembly.class)) {
            AssetLookupPolicy policy = context.getBean(AssetLookupPolicy.class);
            assertTrue(policy.shouldQuery(jdbc, "action"));
            assertTrue(policy.shouldQuery(jdbc, "metric_view"));
            org.mockito.Mockito.verifyNoInteractions(jdbc);
        }
    }
}
