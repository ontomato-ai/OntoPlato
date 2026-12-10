package io.ontomato.dataengine.service.authorization;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import org.springframework.stereotype.Component;

@Component
public final class ManagementOperations {
    public enum Access {
        READ,
        CHANGE;

        public boolean satisfies(Access required) {
            return this == CHANGE || this == required;
        }

        public static Access max(Access first, Access second) {
            return first == CHANGE || second == CHANGE ? CHANGE : READ;
        }

        public static Access parse(String value) {
            return switch (value) {
                case "READ" -> READ;
                case "CHANGE" -> CHANGE;
                case null, default -> throw new IllegalArgumentException("Unknown management access level: " + value);
            };
        }
    }

    public record Operation(String id, String name, Access access, String group) {
        public Operation(String id, String name, Access access) {
            this(id, name, access, defaultGroup(id));
        }
        public Operation {
            if (name == null || name.isBlank()) {
                throw new IllegalArgumentException("Management operation name is required: " + id);
            }
            if (group == null || group.isBlank()) {
                throw new IllegalArgumentException("Management operation group is required: " + id);
            }
        }

        private static String defaultGroup(String id) {
            return id.split("\\.", 2)[0];
        }
    }

    public record Group(String groupId, List<Access> levels, List<Operation> operations) {
        public boolean supports(Access access) {
            return levels.contains(access);
        }

        public boolean supportsRead() {
            return levels.contains(Access.READ);
        }

        public boolean supportsChange() {
            return levels.contains(Access.CHANGE);
        }

        public int operationCount() {
            return operations.size();
        }

        public Access highestAccess() {
            return supportsChange() ? Access.CHANGE : Access.READ;
        }

        public Set<String> readOperationIds() {
            var ids = new LinkedHashSet<String>();
            for (var operation : operations) {
                if (operation.access() == Access.READ) {
                    ids.add(operation.id());
                }
            }
            return Set.copyOf(ids);
        }

        public Set<String> changeOperationIds() {
            var ids = new LinkedHashSet<String>();
            for (var operation : operations) {
                if (operation.access() == Access.CHANGE) {
                    ids.add(operation.id());
                }
            }
            return Set.copyOf(ids);
        }
    }

    public interface Contributor {
        Collection<Operation> managementOperations();
    }

    private static final List<String> GROUP_DISPLAY_ORDER = List.of(
            "members", "member-api-keys", "roles", "authorization", "organization",
            "ontology-model", "business-knowledge", "workflow", "trigger", "programs", "skills",
            "applications", "object-details",
            "episteme", "knowledge-governance",
            "mcp", "published-mcp",
            "feedback", "diagnostics", "ops", "live-logs", "audit-logs", "system-monitoring",
            "settings", "platform", "test-environment", "production-environment");

    private static final Comparator<String> GROUP_ORDER = Comparator
            .comparingInt((String id) -> {
                int idx = GROUP_DISPLAY_ORDER.indexOf(id);
                return idx >= 0 ? idx : Integer.MAX_VALUE;
            })
            .thenComparing(Comparator.naturalOrder());

    private final Map<String, Operation> operations;
    private final Map<String, Group> groups;
    private final List<Group> orderedGroups;

    public ManagementOperations(List<Contributor> contributors) {
        var catalog = new LinkedHashMap<String, Operation>();
        for (var contributor : contributors) {
            for (var operation : contributor.managementOperations()) {
                if (catalog.putIfAbsent(operation.id(), operation) != null) {
                    throw new IllegalStateException("Management operation registered twice: " + operation.id());
                }
            }
        }
        operations = Map.copyOf(catalog);

        var grouped = new LinkedHashMap<String, List<Operation>>();
        operations.values().stream()
                .sorted(Comparator.comparing(Operation::id))
                .forEach(operation -> grouped.computeIfAbsent(operation.group(), ignored -> new ArrayList<>()).add(operation));

        var builtGroups = new LinkedHashMap<String, Group>();
        grouped.keySet().stream().sorted(GROUP_ORDER).forEach(groupId -> {
            var groupOps = List.copyOf(grouped.get(groupId));
            var levels = new ArrayList<Access>(2);
            if (groupOps.stream().anyMatch(op -> op.access() == Access.READ)) levels.add(Access.READ);
            if (groupOps.stream().anyMatch(op -> op.access() == Access.CHANGE)) levels.add(Access.CHANGE);
            builtGroups.put(groupId, new Group(groupId, List.copyOf(levels), groupOps));
        });
        groups = Collections.unmodifiableMap(builtGroups);
        orderedGroups = List.copyOf(builtGroups.values());
    }

    public Operation require(String operationId) {
        var operation = operations.get(operationId);
        if (operation == null) throw new IllegalArgumentException("Unknown management operation: " + operationId);
        return operation;
    }

    public List<Operation> list() {
        return operations.values().stream().sorted(Comparator.comparing(Operation::id)).toList();
    }

    public Group requireGroup(String groupId) {
        var group = groups.get(groupId);
        if (group == null) throw new IllegalArgumentException("Unknown management group: " + groupId);
        return group;
    }

    public void requireGroupGrant(String groupId, Access access) {
        var group = requireGroup(groupId);
        if (!group.supports(access)) {
            throw new IllegalArgumentException(
                    "Management group " + groupId + " does not support access level: " + access);
        }
    }

    public List<Group> groups() {
        return orderedGroups;
    }

    /** Accepted widening: legacy policy had all CHANGE operations of a mixed group without all READ operations. */
    public record LegacyChangeImpliesRead(
            String groupId,
            Set<String> originalOperations,
            Set<String> addedReadOperations) {}

    /** Accepted narrowing: legacy policy only covered part of a group, so the group is not granted automatically. */
    public record LegacyReconfigurationRequired(
            String groupId,
            Set<String> originalOperations) {}

    public record LegacyGroupConversion(
            Map<String, Access> grants,
            List<LegacyChangeImpliesRead> changeImpliesRead,
            List<LegacyReconfigurationRequired> reconfigurationRequired) {}

    /**
     * Converts a policy's legacy per-operation IDs into function-group grants under the non-widening rule:
     * <ul>
     *   <li>All operations of a group (or all READ operations with no partial CHANGE) convert to the exact group level.</li>
     *   <li>All CHANGE operations of a mixed group without all READ operations convert to CHANGE (the only accepted
     *       widening, reported in {@link LegacyGroupConversion#changeImpliesRead()}).</li>
     *   <li>Partial operations of a group are not granted (reported in
     *       {@link LegacyGroupConversion#reconfigurationRequired()} for administrator reconfiguration).</li>
     * </ul>
     */
    public LegacyGroupConversion convertLegacyOperations(Collection<String> operationIds) {
        var byGroup = new TreeMap<String, Set<String>>();
        for (String operationId : operationIds) {
            Operation op = require(operationId);
            byGroup.computeIfAbsent(op.group(), ignored -> new TreeSet<>()).add(op.id());
        }
        var grants = new LinkedHashMap<String, Access>();
        var changeImpliesRead = new ArrayList<LegacyChangeImpliesRead>();
        var reconfigurationRequired = new ArrayList<LegacyReconfigurationRequired>();
        for (var entry : byGroup.entrySet()) {
            String groupId = entry.getKey();
            var requested = Set.copyOf(entry.getValue());
            var group = requireGroup(groupId);
            var readOps = group.readOperationIds();
            var changeOps = group.changeOperationIds();
            var allOps = new TreeSet<String>(readOps);
            allOps.addAll(changeOps);

            if (!changeOps.isEmpty() && requested.containsAll(allOps)) {
                grants.put(groupId, Access.CHANGE);
            } else if (!changeOps.isEmpty() && requested.containsAll(changeOps)) {
                grants.put(groupId, Access.CHANGE);
                var addedReads = new TreeSet<>(readOps);
                addedReads.removeAll(requested);
                changeImpliesRead.add(new LegacyChangeImpliesRead(groupId, requested, Set.copyOf(addedReads)));
            } else if (!readOps.isEmpty() && requested.equals(readOps)) {
                grants.put(groupId, Access.READ);
            } else {
                reconfigurationRequired.add(new LegacyReconfigurationRequired(groupId, requested));
            }
        }
        return new LegacyGroupConversion(
                Collections.unmodifiableMap(grants),
                List.copyOf(changeImpliesRead),
                List.copyOf(reconfigurationRequired));
    }
}
