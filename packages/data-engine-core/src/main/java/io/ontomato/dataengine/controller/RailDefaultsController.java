package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONObject.of;
import static io.ontomato.dataengine.productstorage.RailDefaults.AGENT;
import static io.ontomato.dataengine.productstorage.RailDefaults.APPLICATION;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.StoredRecord;
import io.ontomato.dataengine.productstorage.RailDefaults;
import io.ontomato.dataengine.productstorage.RailDefaults.Item;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementOperations.Operation;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.context.annotation.Bean;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
public class RailDefaultsController {
    private static final String TYPE = "platform:RailDefault";
    private static final String APP_TYPE = "platform:Application";
    private static final String AGENT_TYPE = "platform:AgentDefinition";
    private static final String READ = "settings.rail-defaults.read";
    private static final String CHANGE = "settings.rail-defaults.change";
    private static final String PATH = "/platform/rail-defaults";
    private static final String OPERATIONS = PATH + "/operations/";
    private static final String BUNDLE = "rail_defaults_panel";
    private static final String COPY = "railDefaults.";

    private final RailDefaults defaults;
    private final ApplicationCatalog applications;
    private final AuthorizationService authorization;
    private final ManagementRequestAccess management;
    private final SaTokenIdentityService identity;

    public RailDefaultsController(RailDefaults defaults, ApplicationCatalog applications, AuthorizationService authorization,
            ManagementRequestAccess management, SaTokenIdentityService identity) {
        this.defaults = defaults;
        this.applications = applications;
        this.authorization = authorization;
        this.management = management;
        this.identity = identity;
    }

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        @Override
        public List<Operation> managementOperations() {
            return List.of(new Operation(READ, "Read rail defaults", ManagementOperations.Access.READ),
                    new Operation(CHANGE, "Change rail defaults", ManagementOperations.Access.CHANGE));
        }
    }

    @GetMapping(PATH)
    public JSONObject effective() {
        var user = identity.verifyWorkbenchPanelViewer();
        if (user == null || !user.isEnable() || user.getDomainId() == null)
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "A current domain credential is required");
        return of("success", true, "data", of("items", defaults.effective(user.getDomainId())));
    }

    @Bean
    WorkbenchPanelRead railDefaultsPanelList() {
        return new WorkbenchPanelRead(TYPE, "list", (subject, params) -> {
            management.require(subject, READ);
            Object group = params.get("targetGroup");
            String kind;
            if ("apps".equals(group)) kind = APPLICATION;
            else if ("agents".equals(group)) kind = AGENT;
            else throw new OwnerRefusal("INVALID_TARGET_GROUP", copy(LocaleContextHolder.getLocale(), "invalidGroup"));
            return list(subject, kind, LocaleContextHolder.getLocale());
        });
    }

    private List<JSONObject> list(SubjectContext subject, String kind, Locale locale) {
        String domain = subject.identity().domainId();
        var items = defaults.effective(domain).stream().filter(item -> kind.equals(item.kind())).toList();
        var ids = items.stream().map(Item::id).toList();
        var facts = APPLICATION.equals(kind) ? applicationFacts(subject, ids, locale) : agentFacts(subject, ids);
        var rows = new ArrayList<JSONObject>();
        String type = APPLICATION.equals(kind) ? APP_TYPE : AGENT_TYPE;
        for (int index = 0; index < items.size(); index++) {
            var item = items.get(index);
            var fact = facts.getOrDefault(item.id(), new Fact(item.id(), null, "deleted"));
            var fields = of("available", fact.reason() == null, "canMoveUp", index > 0,
                    "canMoveDown", index + 1 < items.size());
            if (fact.icon() != null) fields.put("icon", fact.icon());
            if (fact.reason() != null) {
                fields.put("unavailableCode", fact.reason());
                fields.put("unavailableReason", copy(locale, fact.reason()));
            }
            rows.add(of("className", type, "primaryKey", item.id(), "label", fact.name(), "fields", fields));
        }
        return rows;
    }

    private record Fact(String name, String icon, String reason) {}

    private Map<String, Fact> applicationFacts(SubjectContext subject, List<String> ids, Locale locale) {
        return applications.railApplications(subject, Set.copyOf(ids), locale).stream().collect(Collectors.toMap(
                ApplicationCatalog.RailApplication::id,
                app -> new Fact(app.name(), app.icon(), app.available() ? null : "forbidden")));
    }

    private Map<String, Fact> agentFacts(SubjectContext subject, List<String> ids) {
        var range = authorization.readObjectRanges(subject, Kind.AGENT, Set.of(Verb.USE)).get(Verb.USE);
        boolean chat = applications.visibleEntries(subject, Set.of("agents")).stream()
                .anyMatch(entry -> "agents".equals(entry.pageKey()));
        return defaults.agents(subject.identity().domainId(), ids).stream().collect(Collectors.toMap(StoredRecord::id, agent -> {
            String reason;
            if (!"agents".equals(agent.definition().path("applicationId").textValue())) reason = "otherApplication";
            else if (!RailDefaults.enabledPlatformAgent(agent)) reason = "disabled";
            else reason = chat && range.admits(agent.id(), agent.ownerId(), agent.effectiveCoauthorIds()) ? null : "forbidden";
            return new Fact(agent.name(), agent.definition().path("icon").textValue(), reason);
        }));
    }

    public record Target(String kind, String objectType, String primaryKey) {}
    public record Input(String direction) {}
    public record Call(Target target, Input input) {}

    @PostMapping(OPERATIONS + "{operation:add|remove|move}")
    public ResponseEntity<JSONObject> write(@PathVariable String operation, @RequestBody Call call, Locale locale) {
        var user = management.require(CHANGE);
        management.require(READ);
        try {
            Item item = item(call.target());
            defaults.change(user.getDomainId(), items -> edit(items, operation, item, call.input(), user.getDomainId()));
            return ResponseEntity.ok(of("kind", "success", "data", of(), "message", copy(locale, operation + ".done")));
        } catch (OwnerRefusal refusal) {
            return ResponseEntity.unprocessableEntity().body(of("kind", "refusal", "code", refusal.code(),
                    "message", copy(locale, refusal.getMessage())));
        }
    }

    private static Item item(Target target) {
        if (target == null || !"object".equals(target.kind()) || target.objectType() == null)
            throw refusal("invalidTarget");
        String kind = switch (target.objectType()) {
            case APP_TYPE -> APPLICATION;
            case AGENT_TYPE -> AGENT;
            default -> throw refusal("invalidTarget");
        };
        try {
            return new Item(kind, target.primaryKey());
        } catch (IllegalArgumentException invalid) {
            throw refusal("invalidTarget");
        }
    }

    private void edit(List<Item> items, String operation, Item item, Input input, String domain) {
        int index = items.indexOf(item);
        switch (operation) {
            case "add" -> {
                if (index >= 0) throw refusal("alreadyAdded");
                if (APPLICATION.equals(item.kind())) {
                    if (!applications.registeredApplicationIds(domain, Set.of(item.id())).contains(item.id()))
                        throw refusal("deleted");
                    if (!applications.railShortcut(domain, item.id())) throw refusal("fixedInRail");
                } else if (defaults.agents(domain, List.of(item.id())).stream().noneMatch(RailDefaults::enabledPlatformAgent)) {
                    throw refusal("agentUnavailable");
                }
                items.add(item);
            }
            case "remove" -> {
                if (index < 0) throw refusal("notSelected");
                items.remove(index);
            }
            case "move" -> {
                if (index < 0) throw refusal("notSelected");
                if (input == null || input.direction() == null) throw refusal("invalidDirection");
                int step = switch (input.direction()) {
                    case "up" -> -1;
                    case "down" -> 1;
                    default -> throw refusal("invalidDirection");
                };
                int neighbor = RailDefaults.neighbor(items, index, step);
                if (neighbor < 0) throw refusal("cannotMove");
                Collections.swap(items, index, neighbor);
            }
        }
    }

    private static OwnerRefusal refusal(String key) {
        return new OwnerRefusal("RAIL_DEFAULT_REFUSED", key);
    }

    private static String copy(Locale locale, String key) {
        return PanelOperationBundles.text(BUNDLE, locale, COPY + key);
    }

    public static List<Declaration> panelOperationDeclarations() {
        return List.of(operation("add"), operation("remove"), operation("move"));
    }

    private static Declaration operation(String name) {
        var empty = of("type", "object", "properties", of(), "additionalProperties", false);
        var move = of("type", "object", "properties",
                of("direction", of("type", "string", "enum", List.of("up", "down"))),
                "required", List.of("direction"), "additionalProperties", false);
        return new Declaration(of("id", COPY + name, "objectType", TYPE, "labelKey", COPY + name + ".label",
                "targetLabelKey", COPY + "targetLabel", "kind", "action", "effect", "write", "batch", false,
                "target", of("source", "input", "input", "item"),
                "targetTypes", of("platformTypes", List.of(APP_TYPE, AGENT_TYPE)),
                "requiredManagement", List.of(READ, CHANGE), "inputSchema", "move".equals(name) ? move : empty,
                "resultSchema", empty, "request", of("path", OPERATIONS + name, "body", "call", "response", "ownerReceipt"),
                "result", of("objectTypes", List.of(TYPE), "objects", List.of(of("from", "target")))), new LabelSource(BUNDLE, COPY));
    }
}
