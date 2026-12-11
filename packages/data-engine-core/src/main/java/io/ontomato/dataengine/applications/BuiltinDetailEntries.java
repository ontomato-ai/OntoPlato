package io.ontomato.dataengine.applications;

import com.alibaba.fastjson2.JSON;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.Set;
import java.util.TreeSet;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;

/**
 * Single owner list of built-in application detail entries that declare {@code detailOf}.
 * Java built-in declarations are loaded directly from {@code classpath*:applications/*.json}
 * and {@code classpath*:application-permissions/*.json};
 * Workbench-owned built-in detail entries are listed alongside them because Workbench reconciles
 * its built-in catalog over HTTP after data-engine startup migrations run.
 */
public final class BuiltinDetailEntries {
    private static final Set<String> WORKBENCH_BUILTIN_DETAIL_ENTRIES = Set.of(
        "home/home-object-detail-body",
        "agents/agents-agent-detail",
        "operations/ops-autotest-case-artifact"
    );

    private static final Set<String> ALL = loadAll();

    private BuiltinDetailEntries() {}

    public static Set<String> all() {
        return ALL;
    }

    private static Set<String> loadAll() {
        var result = new TreeSet<String>(WORKBENCH_BUILTIN_DETAIL_ENTRIES);
        var resolver = new PathMatchingResourcePatternResolver();
        try {
            for (var resource : resolver.getResources("classpath*:applications/*.json")) {
                var builtin = ApplicationCatalogUpgrade.Builtins.readDeclaration(resource);
                for (var use : builtin.declaration().panelUses()) {
                    if (use.isDetailEntry()) {
                        result.add(ApplicationEntryEvents.entryId(builtin.id(), use.id()));
                    }
                }
            }
            for (var resource : resolver.getResources("classpath*:application-permissions/*.json")) {
                var filename = resource.getFilename();
                if (filename == null || !filename.endsWith(".json")) continue;
                var appId = filename.substring(0, filename.length() - ".json".length());
                var raw = JSON.parseObject(resource.getContentAsString(StandardCharsets.UTF_8));
                var uses = raw == null ? null : raw.getList("panelUses", ApplicationPanelUse.class);
                if (uses == null) continue;
                for (var use : uses) {
                    if (use != null && use.isDetailEntry()) {
                        result.add(ApplicationEntryEvents.entryId(appId, use.id()));
                    }
                }
            }
        } catch (IOException error) {
            throw new UncheckedIOException("Failed to read built-in application declarations", error);
        }
        return Collections.unmodifiableSet(result);
    }
}
