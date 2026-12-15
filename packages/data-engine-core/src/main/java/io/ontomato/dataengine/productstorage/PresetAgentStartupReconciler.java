package io.ontomato.dataengine.productstorage;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

/**
 * Reconciles platform-defined agents (presets and system agents) against {@link PresetAgentCatalog}
 * for every domain on every startup after one-shot migrations complete. Inserts only missing agents
 * and their default grants without modifying existing definitions or grants.
 */
@Component
@Order(Ordered.LOWEST_PRECEDENCE - 10)
public class PresetAgentStartupReconciler implements ApplicationRunner {
    private final PresetAgentInitializer initializer;

    PresetAgentStartupReconciler(PresetAgentInitializer initializer) {
        this.initializer = initializer;
    }

    @Override
    public void run(ApplicationArguments args) {
        initializer.reconcileAllDomains();
    }
}
