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
public final class DomainDefaultObjectGrants {
    enum Audience { DOMAIN, USER, ADMIN }

    record EntryRule(Audience audience, Set<String> keys, Set<String> managementOperations) {
        EntryRule {
            Objects.requireNonNull(audience, "entry rule audience must not be null");
            if (keys == null || keys.isEmpty()) {
                throw new IllegalStateException("Entry rule keys must not be empty");
            }
            keys = Collections.unmodifiableSet(new LinkedHashSet<>(keys));
            if (managementOperations == null || managementOperations.isEmpty()) {
                managementOperations = Set.of();
            } else {
                var ops = new LinkedHashSet<String>();
                for (String op : managementOperations) {
                    if (op == null || op.isBlank()) {
                        throw new IllegalStateException("Entry rule management operation must not be blank");
                    }
                    ops.add(op);
                }
                managementOperations = Collections.unmodifiableSet(ops);
            }
        }
    }

    private record Definition(Map<String, EntryRule> entries) {}

    private static final String RESOURCE_PATH = "authorization/domain-default-object-grants.json";
    private static final DomainDefaultObjectGrants SHIPPED = loadShipped();

    private final Map<String, EntryRule> entryRules;
    private final Set<String> allBuiltinEntryKeys;
    private final Set<String> memberEntryKeys;
    private final Set<String> userEntryKeys;
    private final Set<String> userManagementOperationIds;
    private final Set<String> administratorRoleEntryKeys;

    DomainDefaultObjectGrants(Map<String, EntryRule> rawEntries) {
        Objects.requireNonNull(rawEntries, "default entry rules must not be null");
        var entries = new LinkedHashMap<String, EntryRule>(rawEntries.size());
        rawEntries.forEach((code, rule) -> entries.put(Objects.requireNonNull(code), Objects.requireNonNull(rule)));
        this.entryRules = Collections.unmodifiableMap(entries);
        this.allBuiltinEntryKeys = this.entryRules.values().stream()
                .flatMap(rule -> rule.keys().stream())
                .collect(Collectors.toUnmodifiableSet());
        this.memberEntryKeys = entriesFor(this.entryRules, Audience.DOMAIN);
        this.userEntryKeys = entriesFor(this.entryRules, Audience.USER);
        var userOps = new LinkedHashSet<String>();
        this.entryRules.values().stream()
                .filter(rule -> rule.audience() == Audience.USER)
                .forEach(rule -> userOps.addAll(rule.managementOperations()));
        this.userManagementOperationIds = Collections.unmodifiableSet(userOps);
        this.administratorRoleEntryKeys = this.entryRules.values().stream()
                .filter(rule -> rule.audience() != Audience.DOMAIN)
                .flatMap(rule -> rule.keys().stream())
                .collect(Collectors.toUnmodifiableSet());
    }

    static DomainDefaultObjectGrants shipped() {
        return SHIPPED;
    }

    private static DomainDefaultObjectGrants loadShipped() {
        var definition = readDefinition();
        if (definition.entries() == null || definition.entries().isEmpty()) {
            throw new IllegalStateException("Default domain entries must not be empty");
        }
        return new DomainDefaultObjectGrants(definition.entries());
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

    private static Set<String> entriesFor(Map<String, EntryRule> rules, Audience audience) {
        return rules.values().stream()
                .filter(rule -> rule.audience() == audience)
                .flatMap(rule -> rule.keys().stream())
                .collect(Collectors.toUnmodifiableSet());
    }

    Map<String, EntryRule> entryRules() {
        return entryRules;
    }

    Set<String> allBuiltinEntryKeys() {
        return allBuiltinEntryKeys;
    }

    Set<String> memberEntryKeys() {
        return memberEntryKeys;
    }

    Set<String> userEntryKeys() {
        return userEntryKeys;
    }

    Set<String> userManagementOperationIds() {
        return userManagementOperationIds;
    }

    Set<String> administratorRoleEntryKeys() {
        return administratorRoleEntryKeys;
    }

    static Map<String, EntryRule> entries() {
        return SHIPPED.entryRules();
    }

    static Set<String> allBuiltinEntries() {
        return SHIPPED.allBuiltinEntryKeys();
    }

    static Set<String> memberEntries() {
        return SHIPPED.memberEntryKeys();
    }

    static Set<String> userEntries() {
        return SHIPPED.userEntryKeys();
    }

    public static Set<String> userManagementOperations() {
        return SHIPPED.userManagementOperationIds();
    }

    /** Returns the read-only management operations required by the USER entry groups present in {@code grantedEntryKeys}. */
    public static Set<String> userManagementOperationsForEntries(Set<String> grantedEntryKeys) {
        if (grantedEntryKeys == null || grantedEntryKeys.isEmpty()) return Set.of();
        var required = new LinkedHashSet<String>();
        for (var rule : SHIPPED.entryRules().values()) {
            if (rule.audience() != Audience.USER || rule.managementOperations().isEmpty()) continue;
            boolean holdsAnyEntry = rule.keys().stream().anyMatch(grantedEntryKeys::contains);
            if (holdsAnyEntry) {
                required.addAll(rule.managementOperations());
            }
        }
        return Collections.unmodifiableSet(required);
    }

    static Set<String> administratorRoleEntries() {
        return SHIPPED.administratorRoleEntryKeys();
    }
}
