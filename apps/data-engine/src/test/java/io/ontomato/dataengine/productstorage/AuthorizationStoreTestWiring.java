package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/** Connects manually assembled authorization stores to the registry owners Spring supplies in production. */
public final class AuthorizationStoreTestWiring {
    private AuthorizationStoreTestWiring() {}

    public static void connect(JdbcAuthorizationStore store, ApplicationCatalog applications,
            GovernedProductStorageService products, MarketInstallationStore installations) {
        ReflectionTestUtils.setField(store, "applications", applications);
        ReflectionTestUtils.setField(store, "products", products);
        ReflectionTestUtils.setField(store, "installations", installations);
    }

    public static void connectRegistry(JdbcAuthorizationStore store, JdbcTemplate jdbc, TransactionTemplate transactions,
            ObjectMapper json, ApplicationCatalog applications, BuiltinProductCatalog builtins) {
        var installations = new MarketInstallationStore(jdbc, json);
        var products = new GovernedProductStorageService(new GovernedProductStore(jdbc, json), transactions,
                builtins, new PlatformComponentPackageStore(jdbc, json), null, null, applications, null, installations);
        connect(store, applications, products, installations);
    }
}
