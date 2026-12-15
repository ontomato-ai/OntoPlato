package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.TextNode;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationEntryEvents;
import io.ontomato.dataengine.applications.ApplicationEntryEvents.Roots;
import io.ontomato.dataengine.applications.ApplicationPanelReferences.InitialEntryRoot;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.workflow.WorkflowDirectoryEntry;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.BuiltinProductIds;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

/** Computes the permission dependencies of an entry from its declared roots and expanded product definitions. */
@Service
public class GovernedEntryDependencies {
    public record Dependency(String objectType, String objectKey, String verb,
            @JsonInclude(JsonInclude.Include.NON_NULL) String presetKind,
            @JsonInclude(JsonInclude.Include.NON_DEFAULT) boolean missingTarget) {
        Dependency(String objectType, String objectKey, String verb) {
            this(objectType, objectKey, verb, null, false);
        }

        Dependency unresolved() {
            return new Dependency(objectType, objectKey, verb, presetKind, true);
        }
    }
    public record Entry(String entryKey, Roots roots,
                        List<Dependency> dependencies) {}

    public static final String OBJECT_DETAIL_PREFIX = "object-detail:";
    private static final String METRIC_VIEW = "platform:MetricView";
    private static final Set<String> ROW_CONVERSATION_COMPONENTS =
            Set.of("@ontomato/sdk:ObjectList", "@ontomato/sdk:GroupedGrid");
    // Workbench orders the serialized dependency keys in UTF-16 code-unit order.
    private static final Comparator<Dependency> ORDER = Comparator.comparing(Dependency::objectType)
            .thenComparing(dep -> TextNode.valueOf(dep.objectKey()).toString())
            .thenComparing(Dependency::verb);

    private final ApplicationCatalog applications;
    private final GovernedProductStore store;
    private final BuiltinProductCatalog builtins;
    private final PlatformComponentPackageStore platformPackages;
    private final ActionDao actions;
    private final MetricViewDao metrics;
    private final FunctionDao functions;
    private final WorkflowDao workflows;
    private final ObjectMapper json;

    @Autowired
    GovernedEntryDependencies(ApplicationCatalog applications, GovernedProductStore store,
                              @Lazy BuiltinProductCatalog builtins, PlatformComponentPackageStore platformPackages,
                              ActionDao actions, MetricViewDao metrics, FunctionDao functions, WorkflowDao workflows,
                              ObjectMapper json) {
        this.applications = applications;
        this.store = store;
        this.builtins = builtins;
        this.platformPackages = platformPackages;
        this.actions = actions;
        this.metrics = metrics;
        this.functions = functions;
        this.workflows = workflows;
        this.json = json;
    }

    @Transactional(readOnly = true)
    public List<Entry> read(String domainId, String entryKey) {
        var entries = registeredRoots(domainId, entryKey == null ? Set.of() : Set.of(entryKey));
        if (entryKey != null && entries.isEmpty())
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Entry not found");
        return compileEntries(domainId, entries);
    }

    @Transactional(readOnly = true)
    public List<Entry> readRegistered(String domainId, Set<String> entryKeys) {
        return compileEntries(domainId, registeredRoots(domainId, entryKeys));
    }

    /** Compiles the domain-independent built-in dependencies of every registered built-in application entry. */
    @Transactional(readOnly = true)
    public List<Entry> readBuiltinEntries() {
        var roots = ApplicationEntryEvents.rootsInDomain(applications, null, null);
        var compiled = roots.entrySet().stream()
                .map(entry -> new Entry(entry.getKey(), entry.getValue(),
                        compile(entry.getValue(), this::builtinDefinition)))
                .toList();
        var nonBuiltinComponents = compiled.stream()
                .flatMap(entry -> entry.dependencies().stream())
                .filter(dep -> !dep.missingTarget() && "COMPONENT".equals(dep.objectType())
                        && !builtins.exists(Kind.COMPONENT, dep.objectKey()))
                .map(Dependency::objectKey)
                .collect(Collectors.toSet());
        var installedPlatformComponents = platformPackages.findExistingComponentIds(nonBuiltinComponents);
        return compiled.stream()
                .map(entry -> new Entry(entry.entryKey(), entry.roots(),
                        entry.dependencies().stream()
                                .map(dep -> !dep.missingTarget() && "COMPONENT".equals(dep.objectType())
                                        && !builtins.exists(Kind.COMPONENT, dep.objectKey())
                                        && !installedPlatformComponents.contains(dep.objectKey())
                                        ? dep.unresolved() : dep)
                                .toList()))
                .toList();
    }

    @Transactional(readOnly = true)
    public List<Entry> readCandidates(String domainId, List<InitialEntryRoot> candidates) {
        var roots = new LinkedHashMap<String, Roots>();
        for (var entry : candidates) roots.put(entry.entryId(), entry.roots());
        return compileEntries(domainId, roots);
    }

    private Map<String, Roots> registeredRoots(String domainId, Set<String> entryKeys) {
        var roots = new LinkedHashMap<String, Roots>();
        ApplicationEntryEvents.rootsInDomain(applications, domainId, null).forEach((id, root) -> {
            if (entryKeys.isEmpty() || entryKeys.contains(id)) roots.put(id, root);
        });
        if (entryKeys.isEmpty() || entryKeys.stream().anyMatch(id -> id.startsWith(OBJECT_DETAIL_PREFIX))) {
            var mappings = store.list(new ListInput(domainId, false, Kind.OBJECT_DETAIL, null, null,
                    null, true, false, null));
            for (var mapping : mappings.items()) {
                var key = OBJECT_DETAIL_PREFIX + mapping.id();
                if (entryKeys.isEmpty() || entryKeys.contains(key)) {
                    var panel = mapping.definition().required("panelId").asText();
                    roots.put(key, new Roots(List.of(panel), List.of(), null));
                }
            }
        }
        return roots;
    }

    private List<Entry> compileEntries(String domainId, Map<String, Roots> entries) {
        var compiled = entries.entrySet().stream().map(entry -> new Entry(entry.getKey(), entry.getValue(),
                compile(entry.getValue(), target -> definition(domainId, target)))).toList();

        var presetKinds = new LinkedHashSet<String>();
        var agentIds = new LinkedHashSet<String>();
        var nonBuiltinComponentIds = new LinkedHashSet<String>();
        var actionIds = new LinkedHashSet<String>();
        var metricIds = new LinkedHashSet<String>();
        var readFunctionIds = new LinkedHashSet<String>();
        var workflowIds = new LinkedHashSet<String>();

        for (var entry : compiled) {
            for (var dep : entry.dependencies()) {
                if (dep.missingTarget()) continue;
                switch (dep.objectType()) {
                    case "PANEL", "PROJECTION" -> { }
                    case "AGENT" -> {
                        if (dep.presetKind() != null) {
                            presetKinds.add(dep.presetKind());
                        } else {
                            agentIds.add(dep.objectKey());
                        }
                    }
                    case "COMPONENT" -> {
                        if (!builtins.exists(Kind.COMPONENT, dep.objectKey())) {
                            nonBuiltinComponentIds.add(dep.objectKey());
                        }
                    }
                    case "ACTION" -> actionIds.add(dep.objectKey());
                    case "METRIC" -> metricIds.add(dep.objectKey());
                    case "READ_FUNCTION" -> readFunctionIds.add(dep.objectKey());
                    case "WORKFLOW" -> workflowIds.add(dep.objectKey());
                    default -> { }
                }
            }
        }

        var presets = new HashMap<String, String>();
        if (!presetKinds.isEmpty()) {
            var orderedPresets = store.presetAgents(domainId, List.copyOf(presetKinds)).stream()
                    .sorted(Comparator.comparingInt((StoredRecord row) -> row.definition().path("sortOrder").asInt())
                            .thenComparing(StoredRecord::name).thenComparing(StoredRecord::id))
                    .toList();
            for (var row : orderedPresets) {
                presets.putIfAbsent(row.definition().required("kind").asText(), row.id());
            }
        }

        var existingAgents = store.byIds(domainId, Kind.AGENT, List.copyOf(agentIds), false, false).stream()
                .map(StoredRecord::id).collect(Collectors.toSet());
        var existingDomainComponents = store.byIds(domainId, Kind.COMPONENT, List.copyOf(nonBuiltinComponentIds), false, false).stream()
                .map(StoredRecord::id).collect(Collectors.toSet());
        var platformComponentCandidates = nonBuiltinComponentIds.stream()
                .filter(id -> !existingDomainComponents.contains(id))
                .collect(Collectors.toSet());
        var existingPlatformComponents = platformPackages.findExistingComponentIds(platformComponentCandidates);
        var grantableActions = actions.definitionDirectoryEntries(domainId, actionIds).stream()
                .filter(action -> Action.STATUS_PUBLISHED.equals(action.getStatus()))
                .map(Action::getId)
                .collect(Collectors.toSet());
        var existingMetrics = metrics.definitionDirectoryEntries(domainId, metricIds).stream()
                .map(MetricView::getId)
                .collect(Collectors.toSet());
        var existingReadFunctions = functions.queryReadCandidates(domainId, readFunctionIds).stream()
                .filter(fn -> io.ontomato.dataengine.bean.function.Function.OPERATION_READ.equals(fn.getOperation()))
                .map(io.ontomato.dataengine.bean.function.Function::getId)
                .collect(Collectors.toSet());
        var existingWorkflows = workflows.directoryEntries(domainId, workflowIds).stream()
                .map(WorkflowDirectoryEntry::id)
                .collect(Collectors.toSet());

        return compiled.stream().map(entry -> {
            var dependencies = new LinkedHashMap<List<String>, Dependency>();
            for (var dependency : entry.dependencies()) {
                var resolved = resolveDependency(dependency, presets, existingAgents, existingDomainComponents,
                        existingPlatformComponents, grantableActions, existingMetrics,
                        existingReadFunctions, existingWorkflows);
                var key = List.of(resolved.objectType(), resolved.objectKey(), resolved.verb());
                dependencies.merge(key, resolved, (left, right) -> left.presetKind() == null ? right : left);
            }
            return new Entry(entry.entryKey(), entry.roots(), dependencies.values().stream().sorted(ORDER).toList());
        }).toList();
    }

    private Dependency resolveDependency(
            Dependency dependency,
            Map<String, String> presets,
            Set<String> existingAgents,
            Set<String> existingDomainComponents,
            Set<String> existingPlatformComponents,
            Set<String> grantableActions,
            Set<String> existingMetrics,
            Set<String> existingReadFunctions,
            Set<String> existingWorkflows) {
        if (dependency.missingTarget()) return dependency;
        return switch (dependency.objectType()) {
            case "PANEL", "PROJECTION" -> dependency;
            case "AGENT" -> {
                var kind = dependency.presetKind();
                if (kind != null) {
                    var id = presets.get(kind);
                    yield id == null ? dependency.unresolved()
                            : new Dependency(dependency.objectType(), id, dependency.verb(), kind, false);
                }
                yield existingAgents.contains(dependency.objectKey())
                        ? dependency : dependency.unresolved();
            }
            case "COMPONENT" -> builtins.exists(Kind.COMPONENT, dependency.objectKey())
                    || existingDomainComponents.contains(dependency.objectKey())
                    || existingPlatformComponents.contains(dependency.objectKey())
                    ? dependency : dependency.unresolved();
            case "ACTION" -> grantableActions.contains(dependency.objectKey())
                    ? dependency : dependency.unresolved();
            case "METRIC" -> existingMetrics.contains(dependency.objectKey())
                    ? dependency : dependency.unresolved();
            case "READ_FUNCTION" -> existingReadFunctions.contains(dependency.objectKey())
                    ? dependency : dependency.unresolved();
            case "WORKFLOW" -> existingWorkflows.contains(dependency.objectKey())
                    ? dependency : dependency.unresolved();
            default -> dependency.unresolved();
        };
    }

    private JsonNode definition(String domainId, Target target) {
        if (BuiltinProductIds.isReserved(target.id())) {
            return builtinDefinition(target);
        }
        var row = store.find(new Key(domainId, target.kind(), target.id()), true, false);
        return row == null ? null : row.definition();
    }

    private JsonNode builtinDefinition(Target target) {
        if (!BuiltinProductIds.isReserved(target.id())) return null;
        var item = builtins.get(target.kind(), target.id());
        return item == null ? null : item.definition();
    }

    private List<Dependency> compile(Roots roots, Function<Target, JsonNode> definitions) {
        var compilation = new Compilation(definitions);
        roots.agentIds().forEach(id -> {
            if (id.startsWith("preset:")) compilation.presetAgent(id.substring("preset:".length()));
            else compilation.use("AGENT", id);
        });
        var bound = roots.boundPanelRoot();
        for (var id : roots.panelIds()) {
            if (bound == null || bound.alsoUnbound() || !bound.panelId().equals(id))
                compilation.include(Kind.PANEL, id, Map.of());
        }
        if (bound != null) {
            // Each bound field overrides the panel default, including fields with a runtime-only value.
            var inputs = inputValues(json.valueToTree(bound.inputs()), Map.of());
            compilation.include(Kind.PANEL, bound.panelId(), inputs);
        }
        return compilation.dependencies.stream().sorted(ORDER).toList();
    }

    private static final class Compilation {
        private final Function<Target, JsonNode> definitions;
        private final Set<Dependency> dependencies = new HashSet<>();
        private final Set<String> activePanels = new HashSet<>();

        Compilation(Function<Target, JsonNode> definitions) {
            this.definitions = definitions;
        }

        void use(String type, String id) {
            dependencies.add(new Dependency(type, id, "USE"));
        }

        void include(Kind kind, String id, Map<String, JsonNode> inputs) {
            var dependency = new Dependency(kind.name(), id, "USE");
            var definition = definitions.apply(new Target(kind, id));
            if (definition == null) {
                dependencies.add(dependency.unresolved());
                return;
            }
            if (kind == Kind.PANEL && !activePanels.add(id))
                throw new ResponseStatusException(HttpStatus.CONFLICT, "Panel reference cycle: " + id);
            dependencies.add(dependency);
            if (kind == Kind.PANEL) {
                panel(definition.required("manifest"), inputs);
                activePanels.remove(id);
            } else {
                projection(definition, inputs);
            }
        }

        private void panel(JsonNode manifest, Map<String, JsonNode> inputs) {
            var fields = manifest.required("state");
            var state = new HashMap<String, JsonNode>();
            for (var field : fields.properties()) {
                var spec = field.getValue();
                var value = spec.path("default");
                if (!spec.path("personal").asBoolean() && !value.isMissingNode() && !value.isNull())
                    state.put(field.getKey(), value);
            }
            state.putAll(inputs);
            manifest.path("components").forEach(component -> use("COMPONENT", component.asText()));
            manifest.required("members").forEach(member -> {
                var target = member.required("target");
                var wired = inputValues(member.path("inputs"), state);
                if (target.has("fromState")) {
                    candidates(target.required("candidates"), wired);
                } else if (target.has("panelId") || target.has("projectionId")) {
                    fixedTarget(target, wired);
                }
            });
            for (var field : fields.properties()) {
                var spec = field.getValue();
                var name = field.getKey();
                if (!"placement".equals(spec.required("type").required("kind").asText())) continue;
                if (!inputs.containsKey(name)) candidates(spec.required("type").required("candidates"), Map.of());
                var placement = inputs.containsKey(name) ? inputs.get(name) : spec.get("default");
                if (placement != null && !placement.isNull())
                    fixedTarget(placement.required("target"), inputValues(placement.path("inputs"), state));
            }
        }

        private void candidates(JsonNode candidates, Map<String, JsonNode> inputs) {
            candidates.path("panelIds").forEach(id -> include(Kind.PANEL, id.asText(), inputs));
            candidates.path("projectionIds").forEach(id -> include(Kind.PROJECTION, id.asText(), inputs));
        }

        private void fixedTarget(JsonNode target, Map<String, JsonNode> inputs) {
            if (target.has("panelId")) include(Kind.PANEL, target.required("panelId").asText(), inputs);
            else include(Kind.PROJECTION, target.required("projectionId").asText(), inputs);
        }

        private void projection(JsonNode projection, Map<String, JsonNode> inputs) {
            var component = projection.required("componentId").asText();
            use("COMPONENT", component);
            if (projection.has("metricId")) use("METRIC", projection.required("metricId").asText());
            agent(projection.path("conversationEntry").path("target"));
            if (ROW_CONVERSATION_COMPONENTS.contains(component)) {
                var actions = projection.path("config").path("rowActions").path("items");
                if (actions.isArray()) actions.forEach(item -> {
                    if ("conversation".equals(item.path("kind").asText())) agent(item.path("target"));
                });
            }
            projection.path("data").forEach(datum -> {
                var source = datum.required("source").path("object");
                if (source.isMissingNode()) return;
                var object = source.has("literal") ? source.get("literal") : inputs.get(source.required("input").asText());
                if (object != null && !object.isNull()) {
                    var className = object.required("className").asText();
                    var primaryKey = object.required("primaryKey").asText();
                    if (METRIC_VIEW.equals(className) && "result".equals(datum.required("read").asText()))
                        use("METRIC", primaryKey);
                }
            });
            projection.path("operations").forEach(binding -> {
                var operation = binding.required("operation");
                if ("Action".equals(operation.required("kind").asText()))
                    dependencies.add(new Dependency("ACTION", operation.required("id").asText(), "EXECUTE"));
            });
        }

        void presetAgent(String kind) {
            dependencies.add(new Dependency("AGENT", "preset:" + kind, "USE", kind, false));
        }

        private void agent(JsonNode target) {
            switch (target.path("kind").asText()) {
                case "id" -> use("AGENT", target.required("id").asText());
                case "preset" -> presetAgent(target.required("agentKind").asText());
                default -> { } // The entry root supplies the page-default agent.
            }
        }
    }

    private static Map<String, JsonNode> inputValues(JsonNode wiring, Map<String, JsonNode> state) {
        var inputs = new HashMap<String, JsonNode>();
        for (var entry : wiring.properties()) {
            var binding = entry.getValue();
            JsonNode value = binding.get("literal");
            if (binding.has("state")) {
                value = state.get(binding.required("state").asText());
                if (value != null && !value.isNull() && binding.has("field")) {
                    if ("primaryKey".equals(binding.required("field").asText())) value = value.get("primaryKey");
                    else value = value.has("parent") ? value.required("parent").get("objectType") : value.get("className");
                }
            }
            inputs.put(entry.getKey(), value);
        }
        return inputs;
    }
}
