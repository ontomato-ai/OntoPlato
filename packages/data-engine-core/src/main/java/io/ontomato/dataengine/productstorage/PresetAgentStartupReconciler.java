package io.ontomato.dataengine.productstorage;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

/**
 * Reconciles platform-defined agents (presets and system agents) against {@link PresetAgentCatalog}
 * for every domain on every startup after one-shot migrations complete and before built-in entry
 * reconciliation expands {@code preset:*} dependencies. Inserts only missing agents and their
 * default grants without modifying existing definitions or grants.
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 1)
public class PresetAgentStartupReconciler implements ApplicationRunner {
    private final PresetAgentInitializer initializer;

    public PresetAgentStartupReconciler(PresetAgentInitializer initializer) {
        this.initializer = initializer;
    }

    @Override
    public void run(ApplicationArguments args) {
        initializer.reconcileAllDomains();
    }
}
