package io.ontomato.dataengine.service.authorization;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.TypeReference;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.Set;
import org.springframework.core.io.ClassPathResource;

/** Enterprise issuance defaults keyed by the stable entry IDs shipped with the product. */
final class BuiltinEntryDefaults {
    enum Audience { DOMAIN, USER, ADMIN }

    record Rule(Audience audience, Set<String> keys) {}

    static final Map<String, Rule> ENTRIES = readEntries();

    private static Map<String, Rule> readEntries() {
        var resource = new ClassPathResource("authorization/builtin-entry-defaults.json");
        try (var input = resource.getInputStream()) {
            var json = new String(input.readAllBytes(), StandardCharsets.UTF_8);
            return Map.copyOf(JSON.parseObject(json, new TypeReference<Map<String, Rule>>() {}));
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

    private BuiltinEntryDefaults() {}
}
