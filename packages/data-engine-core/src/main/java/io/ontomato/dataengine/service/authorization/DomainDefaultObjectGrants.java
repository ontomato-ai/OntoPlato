package io.ontomato.dataengine.service.authorization;

import com.alibaba.fastjson2.JSON;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.core.io.ClassPathResource;

/** Single source of truth for default object grants issued to a domain across creation and upgrade. */
final class DomainDefaultObjectGrants {
    enum Audience { DOMAIN, USER, ADMIN }

    record EntryRule(Audience audience, Set<String> keys) {
        EntryRule {
            Objects.requireNonNull(audience, "entry rule audience must not be null");
            if (keys == null || keys.isEmpty()) {
                throw new IllegalStateException("Entry rule keys must not be empty");
            }
            keys = Collections.unmodifiableSet(new LinkedHashSet<>(keys));
        }
    }

    private record Definition(Map<String, EntryRule> entries) {}

    private static final String RESOURCE_PATH = "authorization/domain-default-object-grants.json";
    private static final Map<String, EntryRule> ENTRIES;
    private static final Set<String> ALL_BUILTIN_ENTRIES;
    private static final Set<String> MEMBER_ENTRIES;
    private static final Set<String> USER_ENTRIES;
    private static final Set<String> ADMINISTRATOR_ROLE_ENTRIES;

    static {
        var definition = readDefinition();
        if (definition.entries() == null || definition.entries().isEmpty()) {
            throw new IllegalStateException("Default domain entries must not be empty");
        }
        var entries = new LinkedHashMap<String, EntryRule>(definition.entries().size());
        definition.entries().forEach((code, rule) -> entries.put(Objects.requireNonNull(code), Objects.requireNonNull(rule)));
        ENTRIES = Collections.unmodifiableMap(entries);
        ALL_BUILTIN_ENTRIES = ENTRIES.values().stream()
                .flatMap(rule -> rule.keys().stream())
                .collect(Collectors.toUnmodifiableSet());
        MEMBER_ENTRIES = entriesFor(Audience.DOMAIN);
        USER_ENTRIES = entriesFor(Audience.USER);
        ADMINISTRATOR_ROLE_ENTRIES = ENTRIES.values().stream()
                .filter(rule -> rule.audience() != Audience.DOMAIN)
                .flatMap(rule -> rule.keys().stream())
                .collect(Collectors.toUnmodifiableSet());

    }

    private static Definition readDefinition() {
        var resource = new ClassPathResource(RESOURCE_PATH);
        try (var input = resource.getInputStream()) {
            var json = new String(input.readAllBytes(), StandardCharsets.UTF_8);
            var definition = JSON.parseObject(json, Definition.class);
            if (definition == null) {
                throw new IllegalStateException("Failed to parse " + RESOURCE_PATH);
            }
            return definition;
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

    private static Set<String> entriesFor(Audience audience) {
        return ENTRIES.values().stream()
                .filter(rule -> rule.audience() == audience)
                .flatMap(rule -> rule.keys().stream())
                .collect(Collectors.toUnmodifiableSet());
    }

    static Map<String, EntryRule> entries() {
        return ENTRIES;
    }

    static Set<String> allBuiltinEntries() {
        return ALL_BUILTIN_ENTRIES;
    }

    static Set<String> memberEntries() {
        return MEMBER_ENTRIES;
    }

    static Set<String> userEntries() {
        return USER_ENTRIES;
    }

    static Set<String> administratorRoleEntries() {
        return ADMINISTRATOR_ROLE_ENTRIES;
    }

    private DomainDefaultObjectGrants() {}
}
