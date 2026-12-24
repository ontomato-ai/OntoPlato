package io.ontomato.dataengine.applications;

import io.ontomato.dataengine.config.PlatformRefusalException;
import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import com.alibaba.fastjson2.TypeReference;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.applications.ApplicationPanelReferences.InitialEntryRoot;
import io.ontomato.dataengine.applications.ApplicationPanelReferences.ValidatedReferences;
import io.ontomato.dataengine.productstorage.PanelLookup;
import io.ontomato.dataengine.productstorage.PanelLookup.PanelFacts;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.BuiltinProductIds;
import java.nio.charset.StandardCharsets;
import java.text.Collator;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.authorization.AuthorizationWildcards;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryOpeningResult;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.DefinitionState;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.OwnerFacts;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import java.util.*;
import java.util.function.BiFunction;
import java.util.function.Predicate;
import java.util.stream.Stream;
import io.ontomato.dataengine.panelreads.OntologyNeighborScope;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.http.HttpStatus;
import org.springframework.context.i18n.LocaleContextHolder;

@Service
public class ApplicationCatalog {
    private static final org.slf4j.Logger log = LoggerFactory.getLogger(ApplicationCatalog.class);
    public static final String DEFAULT_FRAME_PANEL_ID = "builtin-product-platform-frame";
    static final List<String> CATEGORIES = List.of("business", "build", "admin");

    static boolean validCategory(String category) {
        return category != null && CATEGORIES.contains(category);
    }
    public record EntryOpenDecision(boolean allowed, boolean unavailable, String code, String reason,
                                    Map<String, Object> params) {
        public static final EntryOpenDecision ALLOWED = new EntryOpenDecision(true, false, null, null, Map.of());
        public static EntryOpenDecision forbidden(String code, String reason) {
            return new EntryOpenDecision(false, false, code, reason, Map.of());
        }
        public static EntryOpenDecision unavailable(String code, String reason) {
            return new EntryOpenDecision(false, true, code, reason, Map.of());
        }
    }
    private enum PanelDecision { ALLOWED, FORBIDDEN, UNAVAILABLE }
    public record PanelUseLocation(String applicationId, Map<String, String> names, String useId, String path) {}
    public record PanelFrameUse(String applicationId, Map<String, String> names) {}
    /** Where a panel is used: the entries that show it and the applications that frame their entries with it. */
    public record PanelUsers(List<PanelUseLocation> entries, List<PanelFrameUse> frames) {}
    public record EntryMenu(Map<String, String> names, List<Group> groups, List<ApplicationPanelUse> panelUses, boolean singleEntry) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record SkillNamespace(String kind, String provider, String domainId) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record SkillRef(SkillNamespace namespace, String name) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record Delivery(List<String> panels, List<String> projections, List<String> packages, List<String> agents,
                           List<SkillRef> skills) {}
    private record PanelSettings(String framePanelId, JsonNode theme, Delivery delivery) {
        JSONObject json() {
            var result = new JSONObject();
            if (framePanelId != null) result.put("framePanelId", framePanelId);
            if (theme != null) result.put("theme", JSON.parseObject(theme.toString()));
            if (delivery != null) result.put("delivery", delivery);
            return result;
        }
    }
    public record Group(String key, Map<String,String> names, int sort) {}
    public record Declaration(Map<String,String> names, Map<String,String> descriptions, String icon,
                              List<Group> groups, Boolean includePlatformAgentsInChat, List<ApplicationPanelUse> panelUses) {
        public Declaration(Map<String,String> names, Map<String,String> descriptions, String icon,
                           List<Group> groups, List<ApplicationPanelUse> panelUses) {
            this(names, descriptions, icon, groups, null, panelUses);
        }
        public Declaration {
            panelUses = panelUses == null ? List.of() : panelUses;
        }
    }
    public record Builtin(String id, String kind, String rail, String category, int sort, JSONObject entry,
                          String scheduleAdapter, Declaration declaration,
                          Boolean allowStandalone, Boolean allowSharing, String framePanelId) {
        public Builtin(String id, String kind, String rail, String category, int sort, JSONObject entry,
                       String scheduleAdapter, Declaration declaration) {
            this(id, kind, rail, category, sort, entry, scheduleAdapter, declaration, null, null, null);
        }

        public Builtin(String id, String kind, String rail, String category, int sort, JSONObject entry,
                       String scheduleAdapter, Declaration declaration,
                       Boolean allowStandalone) {
            this(id, kind, rail, category, sort, entry, scheduleAdapter, declaration, allowStandalone, null, null);
        }

        public Builtin(String id, String kind, String rail, String category, int sort, JSONObject entry,
                       String scheduleAdapter, Declaration declaration, Boolean allowStandalone, String framePanelId) {
            this(id, kind, rail, category, sort, entry, scheduleAdapter, declaration, allowStandalone, null, framePanelId);
        }

        public boolean allowsStandalone() {
            return !Boolean.FALSE.equals(allowStandalone);
        }
        public boolean allowsSharing() { return Boolean.TRUE.equals(allowSharing); }
    }

    static boolean allowsStandalone(JSONObject app) {
        return app == null || !Boolean.FALSE.equals(app.get("allowStandalone"));
    }

    static boolean allowsSharing(JSONObject app) {
        return app != null && Boolean.TRUE.equals(app.get("allowSharing"));
    }

    private static Boolean includePlatformAgentsInChat(JSONObject app) {
        return app != null && app.get("includePlatformAgentsInChat") instanceof Boolean flag ? flag : null;
    }

    private record BuiltinEntry(String applicationId, ApplicationPanelUse use) {
        String conflict(String domainId, String domainApplicationId) {
            return "Domain '" + domainId + "' application '" + domainApplicationId + "' uses page key '" + use.pageKey()
                + "', reserved by built-in application '" + applicationId + "' entry '" + use.id() + "' (" + use.path() + ")";
        }
    }

    private static final class BuiltinPageKeys {
        private final Map<String, BuiltinEntry> entries = new HashMap<>();

        BuiltinPageKeys(List<JSONObject> applications) {
            for (var app : applications) {
                if (app.getString("domainId") != null) continue;
                for (var use : app.getList("panelUses", ApplicationPanelUse.class))
                    entries.putIfAbsent(use.pageKey(), new BuiltinEntry(app.getString("id"), use));
            }
        }

        List<ApplicationPanelUse> activeUses(JSONObject app) {
            var uses = app.getList("panelUses", ApplicationPanelUse.class);
            if (app.getString("domainId") == null) return uses;
            return uses.stream().filter(use -> !entries.containsKey(use.pageKey())).toList();
        }

        boolean isReserved(String pageKey) {
            return entries.containsKey(pageKey);
        }

        String localizedConflict(String pageKey, Locale locale) {
            return entries.containsKey(pageKey) ? ApplicationRefusals.pageKeyReservedMessage(locale, pageKey) : null;
        }

        void reportConflicts(List<JSONObject> applications, Set<String> updatedBuiltins) {
            for (var app : applications) {
                var domain = app.getString("domainId");
                if (domain == null) continue;
                for (var use : app.getList("panelUses", ApplicationPanelUse.class)) {
                    var owner = entries.get(use.pageKey());
                    if (owner != null && updatedBuiltins.contains(owner.applicationId()))
                        log.warn("{}; the domain entry '{}' is unavailable", owner.conflict(domain, app.getString("id")), use.id());
                }
            }
        }
    }

    private final JdbcTemplate db;
    private final TransactionTemplate transactions;
    private final ApplicationAccess access;
    private final AuthorizationService authorization;
    private final JSONObject upstreams;
    private final ApplicationIconCatalog icons;
    private final SaTokenIdentityService identity;
    private final MemberPrincipalDirectory principals;
    private final PanelLookup panels;

    public ApplicationCatalog(JdbcTemplate db, TransactionTemplate transactions, ApplicationAccess access,
            @Value("${ONTOMATO_APP_UPSTREAMS:{}}") String upstreams, ApplicationIconCatalog icons, SaTokenIdentityService identity,
            MemberPrincipalDirectory principals, AuthorizationService authorization, PanelLookup panels) {
        this.db = db; this.transactions = transactions; this.access = access;
        this.upstreams = JSON.parseObject(upstreams);
        this.icons = icons; this.identity = identity; this.principals = principals; this.authorization = authorization;
        this.panels = Objects.requireNonNull(panels, "panels");
    }
    public List<JSONObject> all() {
        return loadApplications(false);
    }

    List<JSONObject> loadApplications(boolean includeUpdatedAt) {
        return db.query(APPLICATION_ROWS + APPLICATION_ORDER, applicationRow());
    }

    private static final String APPLICATION_ROWS = "SELECT * FROM sys_application WHERE kind IS NOT NULL";
    private static final String APPLICATION_ORDER = " ORDER BY CASE rail WHEN 'top' THEN 0 WHEN 'apps' THEN 1 ELSE 2 END,sort,id";

    private static RowMapper<JSONObject> applicationRow() {
        return (row, index) -> {
            var app = JSONObject.of("id", row.getString("id"), "domainId", row.getString("domain_id"),
                "ownerService", row.getString("owner_service"), "ownerUserId", row.getString("owner_user_id"),
                "coauthorIds", JSON.parseArray(row.getString("coauthor_ids"), String.class),
                "kind", row.getString("kind"), "names", JSON.parseObject(row.getString("names")),
                "descriptions", JSON.parseObject(row.getString("descriptions")), "icon", row.getString("icon"),
                "rail", railPlacement(row.getString("kind"), row.getString("rail")), "category", row.getString("category"), "sort", row.getInt("sort"), "entry", JSON.parseObject(row.getString("entry")),
                "scheduleAdapter", row.getString("schedule_adapter"),
                "releaseId", row.getString("release_id"),
                "panelUses", JSON.parseArray(row.getString("panel_uses"), ApplicationPanelUse.class),
                "groups", JSON.parseArray(row.getString("groups"), Group.class),
                "panelSettings", JSON.parseObject(row.getString("panel_settings")),
                "allowStandalone", row.getObject("allow_standalone") instanceof Boolean flag ? flag : true,
                "allowSharing", row.getObject("allow_sharing") instanceof Boolean flag && flag,
                "includePlatformAgentsInChat", row.getObject("include_platform_agents_in_chat") instanceof Boolean flag ? flag : null);
            var updated = row.getObject("updated_at", OffsetDateTime.class);
            if (updated != null) app.put("updatedAt", updated.toInstant());
            return app;
        };
    }

    private static boolean isPanelSkillApplication(JSONObject app) {
        return hasPanelUseRegistration(app) && hasAssignedPanelPaths(app);
    }

    static boolean hasPanelUseRegistration(JSONObject app) {
        return panelManaged(app) || !app.getList("panelUses", ApplicationPanelUse.class).isEmpty();
    }

    /** The published panel entries of a domain application that may be shared; empty when it cannot be shared. */
    Optional<Set<String>> shareablePanelUses(String domainId, String applicationId) {
        return find(applicationId)
                .filter(item -> domainId.equals(item.getString("domainId")) && panelManaged(item)
                        && hasAssignedPanelPaths(item) && allowsStandalone(item) && allowsSharing(item))
                .map(app -> app.getList("panelUses", ApplicationPanelUse.class).stream()
                        .filter(ApplicationPanelUse::panelEntry).map(ApplicationPanelUse::id)
                        .collect(java.util.stream.Collectors.toUnmodifiableSet()));
    }

    private List<JSONObject> applicationsInDomain(String domainId) {
        return all().stream().filter(app -> app.getString("domainId") == null
            || Objects.equals(app.getString("domainId"), domainId)).toList();
    }
    public record ApplicationEntries(JSONObject application, List<ApplicationPanelUse> entries) {}

    public List<ApplicationEntries> entriesInDomain(String domainId) {
        var apps = applicationsInDomain(domainId);
        var pageKeys = new BuiltinPageKeys(apps);
        return apps.stream().map(app -> new ApplicationEntries(app, actualEntries(app, pageKeys))).toList();
    }

    public JSONObject require(String id) {
        return require(all(), id);
    }
    public Optional<JSONObject> find(String id) {
        return all().stream().filter(a -> id.equals(a.getString("id"))).findFirst();
    }
    private static JSONObject require(List<JSONObject> apps, String id) {
        return apps.stream().filter(a -> id.equals(a.getString("id"))).findFirst()
            .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Application not found"));
    }
    public boolean inDomain(JSONObject app, User user) {
        return inDomainId(app, user.getDomainId());
    }

    private static boolean inDomainId(JSONObject app, String domainId) {
        return app.getString("domainId") == null || Objects.equals(app.getString("domainId"), domainId);
    }
    public record VisibleEntry(String id, String applicationId, Map<String, String> names, String pageKey) {
        public VisibleEntry {
            names = Objects.requireNonNullElse(names, Map.of());
        }
    }

    public List<VisibleEntry> visibleEntries(User user) {
        return visibleEntries(new ApplicationSubject(user));
    }

    public List<VisibleEntry> visibleEntries(SubjectContext subject) {
        return visibleEntries(catalogueSubject(subject));
    }

    public List<VisibleEntry> visibleEntries(SubjectContext subject, Set<String> applicationIds) {
        var caller = catalogueSubject(subject);
        return visibleEntries(caller, applicationsInDomain(caller.actor.domainId(), applicationIds), applicationIds::contains);
    }

    private List<JSONObject> applicationsInDomain(String domainId, Set<String> applicationIds) {
        // Built-in page-key reservations also apply when their applications are outside the selection.
        return db.query(APPLICATION_ROWS + " AND (domain_id IS NULL OR (domain_id = ? AND id = ANY (?)))" + APPLICATION_ORDER,
                applicationRow(), domainId, new SqlArrayValue("varchar", applicationIds.toArray()));
    }

    private List<VisibleEntry> visibleEntries(ApplicationSubject subject) {
        return visibleEntries(subject, applicationsInDomain(subject.actor.domainId()), id -> true);
    }

    private List<VisibleEntry> visibleEntries(ApplicationSubject subject, List<JSONObject> apps, Predicate<String> selected) {
        var pageKeys = new BuiltinPageKeys(apps);
        return apps.stream().filter(app -> selected.test(app.getString("id"))).flatMap(app -> {
            var appId = app.getString("id");
            var entries = actualEntries(app, pageKeys);
            boolean maintain = subject.canEdit(app);
            return entries.stream().filter(entry -> maintain || subject.decision(app, entry).allowed())
                    .map(entry -> visibleEntry(appId, entry));
        }).toList();
    }

    public Set<String> openableEntryIds(SubjectContext context) {
        var subject = catalogueSubject(context);
        var apps = applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        subject.preloadPanels(apps, pageKeys);
        var keys = new LinkedHashSet<String>();
        for (var app : apps) {
            for (var entry : actualEntries(app, pageKeys)) {
                if (openEntryDecision(app, entry, subject).allowed()) {
                    keys.add(ApplicationEntryEvents.entryId(app.getString("id"), entry.id()));
                }
            }
        }
        return keys;
    }

    private static VisibleEntry visibleEntry(String appId, ApplicationPanelUse entry) {
        return new VisibleEntry(ApplicationEntryEvents.entryId(appId, entry.id()), appId, entry.names(), entry.pageKey());
    }

    public record ProductGraphCandidate(String id, boolean canMaintain, JSONObject references, List<VisibleEntry> maintainableEntries) {}

    public List<ProductGraphCandidate> productGraphCandidates(SubjectContext subject, Set<String> candidatePanels) {
        if (candidatePanels.isEmpty()) return List.of();
        var caller = catalogueSubject(subject);
        var apps = applicationsInDomain(caller.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        var candidates = new ArrayList<ProductGraphCandidate>();
        for (var app : apps.stream().sorted(Comparator.comparing(row -> row.getString("id"))).toList()) {
            boolean maintain = caller.canEdit(app);
            if (!maintain && !canEnter(app, caller, pageKeys)) continue;
            var uses = catalogueEntries(app, caller, maintain, pageKeys).stream().filter(ApplicationPanelUse::panelEntry)
                .filter(use -> candidatePanels.contains(use.panelId())).toList();
            var panelIds = uses.stream().map(ApplicationPanelUse::panelId).distinct().toList();
            var references = new JSONObject();
            putCatalogueFramePanel(references, app, maintain);
            if (references.containsKey("framePanelId") && !candidatePanels.contains(references.getString("framePanelId")))
                references.remove("framePanelId");
            if (panelIds.isEmpty() && !references.containsKey("framePanelId")) continue;

            var id = app.getString("id");
            references.put("id", id);
            references.put("names", app.getJSONObject("names"));
            references.put("canMaintain", maintain);
            references.put("panelIds", panelIds);
            references.put("defaultAgentIds", uses.stream().map(ApplicationPanelUse::defaultAgent)
                .filter(agent -> agent != null && "id".equals(agent.kind())).map(DefaultAgentTarget::id).distinct().toList());
            var entries = maintain ? actualEntries(app, pageKeys).stream().map(entry -> visibleEntry(id, entry)).toList()
                : List.<VisibleEntry>of();
            candidates.add(new ProductGraphCandidate(id, maintain, references, entries));
        }
        return candidates;
    }

    public List<JSONObject> visible(User user) {
        return visible(new ApplicationSubject(user));
    }

    List<JSONObject> visible(SubjectContext subject) {
        return visible(catalogueSubject(subject));
    }

    List<JSONObject> panelNeighborFacts(SubjectContext context, OntologyNeighborScope scope, boolean includeLinks) {
        var subject = catalogueSubject(context);
        var apps = scope.outgoing() ? applicationsInDomain(subject.actor.domainId(), Set.of(scope.centerId()))
                : applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        var rows = new ArrayList<JSONObject>();
        for (var app : apps) {
            var id = app.getString("id");
            if (scope.outgoing() && !scope.centerId().equals(id)) continue;
            if (!scope.outgoing() && pageKeys.activeUses(app).stream()
                    .noneMatch(use -> scope.centerId().equals(use.panelId()))) continue;
            var admitted = admittedEntries(app, subject, pageKeys);
            if (admitted.isEmpty()) continue;
            List<String> panels = includeLinks && hasPanelUseRegistration(app) ? admitted.stream().filter(ApplicationPanelUse::panelEntry)
                .map(ApplicationPanelUse::panelId).filter(Objects::nonNull)
                .filter(panelId -> scope.outgoing() || scope.centerId().equals(panelId)).distinct().toList() : List.of();
            if (scope.outgoing() || !panels.isEmpty())
                rows.add(neighborApplication(app, panels));
        }
        return rows;
    }

    public List<JSONObject> ontologyApplicationNames(SubjectContext context, Set<String> ids) {
        if (ids.isEmpty()) return List.of();
        var subject = catalogueSubject(context);
        var apps = applicationsInDomain(subject.actor.domainId(), ids);
        var pageKeys = new BuiltinPageKeys(apps);
        return apps.stream().filter(app -> ids.contains(app.getString("id")) && canEnter(app, subject, pageKeys))
                .map(app -> neighborApplication(app, List.of())).toList();
    }

    private static JSONObject neighborApplication(JSONObject app, List<String> panels) {
        return JSONObject.of("id", app.getString("id"), "names", app.getJSONObject("names"),
                "kind", app.getString("kind"), "panelIds", panels);
    }

    private List<JSONObject> visible(ApplicationSubject subject) {
        var apps = applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        subject.preloadPanels(apps, pageKeys);
        var visible = new ArrayList<JSONObject>();
        for (var app : apps) {
            var admitted = admittedEntries(app, subject, pageKeys);
            if (!admitted.isEmpty()) visible.add(summaryView(app, pageKeys, admitted));
        }
        return List.copyOf(visible);
    }
    private record CatalogueKey(String id, String name, Instant updatedAt) {}
    private record CatalogueRow(JSONObject app, CatalogueKey key) {}

    private static final Comparator<CatalogueKey> UPDATED_CATALOGUE_ORDER =
        Comparator.comparing(CatalogueKey::updatedAt).reversed().thenComparing(CatalogueKey::id);

    private static CatalogueKey catalogueKey(JSONObject app, String name) {
        return new CatalogueKey(app.getString("id"), name,
            app.get("updatedAt") instanceof Instant ts ? ts : Instant.EPOCH);
    }

    List<JSONObject> builderProjects(SubjectContext subject, String search) {
        var caller = catalogueSubject(subject);
        var apps = loadApplications(true).stream().filter(app -> inDomainId(app, caller.actor.domainId())).toList();
        var pageKeys = new BuiltinPageKeys(apps);
        if (apps.stream().filter(app -> "app-builder".equals(app.getString("id")))
                .noneMatch(app -> !admittedEntries(app, caller, pageKeys).isEmpty()))
            throw denied();

        var keyword = search.strip().toLowerCase(Locale.ROOT);
        return apps.stream().filter(app -> matchesCatalogue(app, keyword))
            .map(app -> new CatalogueRow(app, catalogueKey(app, null)))
            .sorted(Comparator.comparing(CatalogueRow::key, UPDATED_CATALOGUE_ORDER))
            .filter(row -> caller.canEdit(row.app()))
            // The original rail reads at most twenty pages of one hundred maintainable entries.
            .limit(2_000)
            .map(CatalogueRow::app)
            .filter(app -> canEditEntries(app, true))
            .map(app -> {
                var project = builderMetadata(app).fluentPut("id", app.getString("id")).fluentPut("canEditEntries", true);
                if (app.get("updatedAt") instanceof Instant ts) project.put("updatedAt", ts.toString());
                return project;
            }).toList();
    }

    public JSONObject catalogue(User user, String search, String scope, String cursor, int size, String sort, Locale locale) {
        return catalogue(user, search, scope, cursor, null, size, sort, locale);
    }

    public JSONObject catalogue(User user, String search, String scope, String cursor, Integer page, int size, String sort, Locale locale) {
        return catalogue(new ApplicationSubject(user), search, scope, cursor, page, size, sort, locale);
    }

    public JSONObject catalogue(SubjectContext subject, String search, String scope, String cursor, Integer page,
            int size, String sort, Locale locale) {
        return catalogue(catalogueSubject(subject), search, scope, cursor, page, size, sort, locale);
    }

    private ApplicationSubject catalogueSubject(SubjectContext subject) {
        // Application records name Java users as owners and authors; panel definitions name the Workbench principal.
        return new ApplicationSubject(subject.asJavaUser(), subject);
    }

    private JSONObject catalogue(ApplicationSubject subject, String search, String scope, String cursor, Integer page,
            int size, String sort, Locale locale) {
        if (!List.of("visible", "maintainable", "mine", "shared").contains(scope))
            throw bad("Catalogue scope must be visible, maintainable, mine or shared");
        if (size < 1 || size > 100) throw bad("Catalogue size must be between 1 and 100");
        if (page != null && page < 1) throw bad("Catalogue page must be at least 1");

        var byId = Comparator.comparing(CatalogueKey::id);
        var order = switch (sort) {
            case "id" -> byId;
            case "name" -> {
                // Compare display names in the reader's locale, respecting accents and case.
                var collator = Collator.getInstance(locale);
                collator.setStrength(Collator.TERTIARY);
                collator.setDecomposition(Collator.CANONICAL_DECOMPOSITION);
                yield Comparator.comparing(CatalogueKey::name, collator).thenComparing(byId);
            }
            case "updated" -> UPDATED_CATALOGUE_ORDER;
            default -> throw bad("Catalogue sort must be id, name or updated");
        };
        var cursorType = "name".equals(sort) ? "name-" + locale.toLanguageTag() : sort;
        var after = cursor == null ? null : parseCatalogueCursor(cursor, sort, cursorType);
        var keyword = search.strip().toLowerCase(Locale.ROOT);
        var rows = new ArrayList<JSONObject>();
        var apps = loadApplications(true).stream().filter(app -> inDomainId(app, subject.actor.domainId())).toList();
        var pageKeys = new BuiltinPageKeys(apps);
        var ordered = apps.stream().filter(app -> matchesCatalogue(app, keyword))
            .map(app -> new CatalogueRow(app, catalogueKey(app, "name".equals(sort) ? catalogueName(app, locale) : null)))
            .sorted(Comparator.comparing(CatalogueRow::key, order)).toList();
        var matched = new ArrayList<CatalogueRow>();
        var maintainFlags = new ArrayList<Boolean>();
        String ownerId = subject.actor.userId();
        for (var row : ordered) {
            var app = row.app();
            boolean maintain = subject.canEdit(app);
            if (!canViewCatalogue(app, subject, pageKeys, maintain)) continue;
            boolean isMine = app.getString("domainId") != null && Objects.equals(app.getString("ownerUserId"), ownerId);
            if ("maintainable".equals(scope) && !maintain) continue;
            if ("mine".equals(scope) && !isMine) continue;
            if ("shared".equals(scope) && isMine) continue;
            matched.add(row);
            maintainFlags.add(maintain);
        }
        int total = matched.size();
        var ownerIds = matched.stream()
            .map(r -> r.app().getString("ownerUserId"))
            .filter(id -> id != null && !id.isBlank())
            .distinct().toList();
        var ownerNames = principals.principalNames(subject.actor.domainId(), ownerIds);
        var domainOpenEntries = access.domainOpenEntryIds(subject.actor.domainId());
        var managed = "maintainable".equals(scope) && !matched.isEmpty()
                ? access.managedApplicationIds(subject.actor.domainId()) : Set.<String>of();
        CatalogueKey last = null;
        if (page != null && after == null) {
            int start = (page - 1) * size;
            int end = Math.min(start + size, total);
            for (int i = start; i < end; i++) {
                var row = matched.get(i);
                var app = row.app();
                boolean maintain = maintainFlags.get(i);
                var summary = catalogueSummary(app, maintain, catalogueEntries(app, subject, maintain, pageKeys).size(), ownerNames,
                        domainWideEntriesSummary(app, subject, maintain, pageKeys, domainOpenEntries, locale), locale);
                if ("maintainable".equals(scope)) summary.put("managed", managed.contains(app.getString("id")));
                rows.add(summary);
                last = row.key();
            }
            if (end < total && last != null)
                return JSONObject.of("rows", rows, "total", total, "nextCursor", catalogueCursor(last, sort, cursorType));
            return JSONObject.of("rows", rows, "total", total);
        }
        for (int i = 0; i < matched.size(); i++) {
            var row = matched.get(i);
            if (after != null && order.compare(row.key(), after) <= 0) continue;
            var app = row.app();
            boolean maintain = maintainFlags.get(i);
            if (rows.size() == size)
                return JSONObject.of("rows", rows, "total", total, "nextCursor", catalogueCursor(last, sort, cursorType));
            var summary = catalogueSummary(app, maintain, catalogueEntries(app, subject, maintain, pageKeys).size(), ownerNames,
                    domainWideEntriesSummary(app, subject, maintain, pageKeys, domainOpenEntries, locale), locale);
            if ("maintainable".equals(scope)) summary.put("managed", managed.contains(app.getString("id")));
            rows.add(summary);
            last = row.key();
        }
        return JSONObject.of("rows", rows, "total", total);
    }

    public JSONObject catalogueCount(User user) {
        return countApplications(new ApplicationSubject(user), true);
    }

    public JSONObject catalogueCount(SubjectContext subject) {
        return countApplications(catalogueSubject(subject), true);
    }

    public JSONObject navigationCount(User user) {
        return countApplications(new ApplicationSubject(user), false);
    }

    JSONObject navigationCount(SubjectContext subject) {
        return countApplications(catalogueSubject(subject), false);
    }

    private JSONObject countApplications(ApplicationSubject subject, boolean includeMaintainable) {
        var apps = db.query("""
            SELECT id, domain_id, owner_user_id, coauthor_ids, entry, panel_uses, panel_settings
            FROM sys_application WHERE kind IS NOT NULL AND (domain_id IS NULL OR domain_id=?)
            """, (row, index) -> JSONObject.of(
                "id", row.getString("id"), "domainId", row.getString("domain_id"),
                "ownerUserId", row.getString("owner_user_id"),
                "coauthorIds", JSON.parseArray(row.getString("coauthor_ids"), String.class),
                "entry", JSON.parseObject(row.getString("entry")),
                "panelUses", JSON.parseArray(row.getString("panel_uses"), ApplicationPanelUse.class),
                "panelSettings", JSON.parseObject(row.getString("panel_settings"))), subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        subject.preloadPanels(apps, pageKeys);
        var ids = apps.stream()
            .filter(app -> (includeMaintainable && subject.canEdit(app)) || canEnter(app, subject, pageKeys))
            .map(app -> app.getString("id")).toArray(String[]::new);
        return JSONObject.of("total", db.queryForObject("SELECT COUNT(*) FROM sys_application WHERE id=ANY(?)",
            Long.class, new SqlArrayValue("varchar", ids)));
    }

    Map<String, String> namesInDomain(String domainId, Set<String> ids, Locale locale) {
        if (ids.isEmpty()) return Map.of();
        return db.query("""
            SELECT id, names FROM sys_application WHERE kind IS NOT NULL AND domain_id=? AND id=ANY(?)
            """, (row, index) -> {
                String id = row.getString("id");
                var name = localizedText(JSON.parseObject(row.getString("names")), locale);
                return Map.entry(id, name == null ? id : name);
            }, domainId, new SqlArrayValue("varchar", ids.toArray())).stream()
            .collect(java.util.stream.Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue));
    }

    private static String catalogueName(JSONObject app, Locale locale) {
        var name = localizedText(app.getJSONObject("names"), locale);
        return name != null ? name : app.getString("id");
    }

    public record RailApplication(String id, String name, String icon, boolean available) {}

    public List<RailApplication> railApplications(SubjectContext context, Set<String> ids, Locale locale) {
        var caller = catalogueSubject(context);
        var apps = applicationsInDomain(caller.actor.domainId(), ids);
        var pageKeys = new BuiltinPageKeys(apps);
        return apps.stream().filter(app -> ids.contains(app.getString("id")))
            .map(app -> new RailApplication(app.getString("id"), catalogueName(app, locale), app.getString("icon"),
                canEnter(app, caller, pageKeys))).toList();
    }

    public Map<String, String> catalogueApplicationNames(SubjectContext subject, Locale locale) {
        var caller = catalogueSubject(subject);
        var apps = applicationsInDomain(caller.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        var names = new LinkedHashMap<String, String>();
        for (var app : apps) {
            if (canViewCatalogue(app, caller, pageKeys, caller.canEdit(app)))
                names.put(app.getString("id"), catalogueName(app, locale));
        }
        return names;
    }

    public String catalogueApplicationName(String id, SubjectContext subject, Locale locale) {
        var caller = catalogueSubject(subject);
        var apps = applicationsInDomain(caller.actor.domainId());
        var app = apps.stream().filter(candidate -> id.equals(candidate.getString("id"))).findFirst()
            .orElseThrow(() -> catalogueNotFound(locale, CatalogueView.PANEL_RECORD));
        if (!canViewCatalogue(app, caller, new BuiltinPageKeys(apps), caller.canEdit(app)))
            throw catalogueNotFound(locale, CatalogueView.PANEL_RECORD);
        return catalogueName(app, locale);
    }

    public String builtinName(String id, Locale locale) {
        var names = db.queryForObject("""
            SELECT names::text FROM sys_application
            WHERE id=? AND domain_id IS NULL AND kind IN ('native','link')
            """, String.class, id);
        return localizedText(JSON.parseObject(names), locale);
    }

    static boolean validLocalizedNames(Map<String, String> names) {
        return names != null && !names.isEmpty()
            && names.values().stream().allMatch(value -> value != null && !value.isBlank());
    }

    static String localizedText(Map<?, ?> texts, Locale locale) {
        if (texts == null || texts.isEmpty()) return null;
        for (var tag : List.of(locale.toLanguageTag(), locale.getLanguage(), "en")) {
            if (tag != null && !tag.isEmpty() && texts.get(tag) instanceof String value && !value.isBlank()) return value;
        }
        for (var value : texts.values()) {
            if (value instanceof String text && !text.isBlank()) return text;
        }
        return null;
    }

    private static String catalogueCursor(CatalogueKey key, String sort, String cursorType) {
        if ("id".equals(sort)) return key.id();
        var value = "name".equals(sort) ? key.name() : key.updatedAt().toString();
        return cursorType + "." + key.id() + "." +
            Base64.getUrlEncoder().withoutPadding().encodeToString(value.getBytes(StandardCharsets.UTF_8));
    }

    private static CatalogueKey parseCatalogueCursor(String cursor, String sort, String cursorType) {
        if ("id".equals(sort)) {
            validateId(cursor);
            return new CatalogueKey(cursor, null, null);
        }
        var parts = cursor.split("\\.", 3);
        if (parts.length != 3 || !cursorType.equals(parts[0]) || parts[2].isEmpty())
            throw bad("Invalid catalogue cursor for this sort and locale");
        validateId(parts[1]);
        try {
            var value = new String(Base64.getUrlDecoder().decode(parts[2]), StandardCharsets.UTF_8);
            return "name".equals(sort) ? new CatalogueKey(parts[1], value, null)
                : new CatalogueKey(parts[1], null, Instant.parse(value));
        } catch (IllegalArgumentException | DateTimeParseException ex) {
            throw bad("Invalid catalogue cursor");
        }
    }

    public JSONObject catalogueRecord(String id, User user) {
        return catalogueRecord(id, user, Locale.ENGLISH);
    }

    public JSONObject catalogueRecord(String id, User user, Locale locale) {
        return catalogueDetail(id, new ApplicationSubject(user), locale, CatalogueView.RECORD);
    }

    JSONObject cataloguePanelRecord(String id, SubjectContext subject, Locale locale) {
        return catalogueDetail(id, catalogueSubject(subject), locale, CatalogueView.PANEL_RECORD);
    }

    JSONObject builderProjectRecord(String id, SubjectContext subject, Locale locale) {
        return catalogueDetail(id, catalogueSubject(subject), locale, CatalogueView.BUILDER_RECORD);
    }

    JSONObject builderProjectRecord(String id, User user, Locale locale, boolean snapshot) {
        return catalogueDetail(id, new ApplicationSubject(user), locale,
            snapshot ? CatalogueView.BUILDER_HTTP_RECORD : CatalogueView.BUILDER_HTTP_METADATA);
    }

    JSONObject catalogueDeleteAvailability(String id, SubjectContext subject, Locale locale) {
        return catalogueDetail(id, catalogueSubject(subject), locale, CatalogueView.DELETE_AVAILABILITY);
    }

    JSONObject cataloguePanelEntries(String id, SubjectContext subject, Locale locale, boolean rows) {
        return catalogueDetail(id, catalogueSubject(subject), locale, rows ? CatalogueView.ENTRY_ROWS : CatalogueView.ENTRIES);
    }

    JSONObject builderProjectMetadata(String id, SubjectContext subject, Locale locale) {
        return catalogueDetail(id, catalogueSubject(subject), locale, CatalogueView.BUILDER_METADATA);
    }

    private static JSONObject builderMetadata(JSONObject app) {
        return JSONObject.of("names", app.getJSONObject("names"), "descriptions", app.getJSONObject("descriptions"),
            "icon", app.getString("icon"));
    }

    JSONObject catalogueUsedPanels(String id, SubjectContext subject, Locale locale) {
        return catalogueDetail(id, catalogueSubject(subject), locale, CatalogueView.USED_PANELS);
    }

    JSONObject catalogueReferenceGraph(String id, SubjectContext subject, Locale locale) {
        return catalogueDetail(id, catalogueSubject(subject), locale, CatalogueView.REFERENCE_GRAPH);
    }

    private enum CatalogueView { RECORD, PANEL_RECORD, DELETE_AVAILABILITY, ENTRIES, ENTRY_ROWS, USED_PANELS, REFERENCE_GRAPH,
        BUILDER_METADATA, BUILDER_RECORD, BUILDER_HTTP_METADATA, BUILDER_HTTP_RECORD }

    private JSONObject catalogueDetail(String id, ApplicationSubject subject, Locale locale, CatalogueView view) {
        boolean entriesOnly = view == CatalogueView.ENTRIES || view == CatalogueView.ENTRY_ROWS;
        var apps = all();
        var app = apps.stream().filter(a -> id.equals(a.getString("id"))).findFirst()
            .orElseThrow(() -> catalogueNotFound(locale, view));
        var edit = subject.editableInDomain(app) ? subject.editDecision(app, null) : null;
        boolean maintain = edit != null && edit.allowed();
        var pageKeys = new BuiltinPageKeys(apps);
        if (!canViewCatalogue(app, subject, pageKeys, maintain))
            throw catalogueNotFound(locale, view);
        if (view == CatalogueView.DELETE_AVAILABILITY) return JSONObject.of("canMaintain", maintain);
        if (view == CatalogueView.BUILDER_METADATA || view == CatalogueView.BUILDER_HTTP_METADATA) {
            if (!canEditEntries(app, maintain)) {
                var message = "Application cannot be edited in App Builder";
                if (!maintain && edit != null && panelManaged(app))
                    throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", message, edit.params());
                if (view == CatalogueView.BUILDER_HTTP_METADATA)
                    throw new AgentHttpException(403, "FORBIDDEN", message);
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, message);
            }
            return builderMetadata(app);
        }
        if (view == CatalogueView.BUILDER_RECORD || view == CatalogueView.BUILDER_HTTP_RECORD) {
            if (!maintain) {
                var message = "Application edit permission required";
                if (edit != null)
                    throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "PRODUCT_FORBIDDEN", message, edit.params());
                throw new AgentHttpException(403, "PRODUCT_FORBIDDEN", message);
            }
            if (!canEditEntries(app, maintain))
                throw new AgentHttpException(403, "FORBIDDEN", "Application has no editable source");
        }
        var uses = catalogueEntries(app, subject, maintain, pageKeys);
        if (view == CatalogueView.USED_PANELS || view == CatalogueView.REFERENCE_GRAPH) {
            var panelIds = uses.stream().filter(ApplicationPanelUse::panelEntry).map(ApplicationPanelUse::panelId).distinct().toList();
            var facts = JSONObject.of("panelIds", panelIds);
            if (view == CatalogueView.REFERENCE_GRAPH) {
                facts.put("id", id);
                facts.put("names", app.get("names"));
                putCatalogueFramePanel(facts, app, maintain);
            }
            return facts;
        }
        var groups = app.getList("groups", Group.class);
        if (!maintain) {
            var usedGroups = new HashSet<>(uses.stream().map(ApplicationPanelUse::groupKey).toList());
            groups = groups.stream().filter(group -> usedGroups.contains(group.key())).toList();
        }
        if (view == CatalogueView.ENTRY_ROWS) {
            var copy = GovernancePanelCopy.of(locale != null ? locale.toLanguageTag() : "en");
            return JSONObject.of("panelUses", uses, "groups", groups, "canEditEntries", canEditEntries(app, maintain),
                "entryAdmissions", access.entryAdmissions(subject.actor.domainId(), id, uses, copy));
        }

        JSONObject result;
        if (entriesOnly) {
            result = JSONObject.of("applicationId", id);
        } else {
            var ownerId = app.getString("ownerUserId");
            var ownerNames = ownerId != null && !ownerId.isBlank()
                ? principals.principalNames(subject.actor.domainId(), List.of(ownerId))
                : Map.<String, String>of();
            result = catalogueSummary(app, maintain, uses.size(), ownerNames, locale);
            if (access.isManagedApplication(app.getString("domainId"), id)) {
                result.put("managed", true);
                result.put("managedReason", access.managedApplicationReason(locale));
            }
            boolean canReadPolicies = access.canReadPolicies(subject.context());
            result.put("canReadPolicies", canReadPolicies);
            if (canReadPolicies) {
                var domainPolicyId = access.domainPolicyId(subject.actor.domainId());
                if (domainPolicyId != null) result.put("domainPolicyId", domainPolicyId);
            }
        }
        if (!entriesOnly && includePlatformAgentsInChat(app) != null)
            result.put("includePlatformAgentsInChat", includePlatformAgentsInChat(app));
        result.put("entry", maintain ? publicEntry(app) : publicEntry(app, admittedEntries(app, subject, pageKeys)));
        result.put("panelUses", uses);
        result.put("groups", groups);
        var settings = app.getJSONObject("panelSettings");
        if (maintain && !entriesOnly) {
            result.putAll(settings);
        } else if (settings != null) {
            putCatalogueFramePanel(result, app, maintain);
            if (settings.containsKey("theme") && (maintain || settings.get("theme") != null)) {
                result.put("theme", settings.get("theme"));
            }
        }
        return result;
    }

    private static void putCatalogueFramePanel(JSONObject result, JSONObject app, boolean maintain) {
        var settings = app.getJSONObject("panelSettings");
        if (settings != null && settings.containsKey("framePanelId")) {
            var framePanelId = settings.getString("framePanelId");
            if (maintain || panelManaged(app) || BuiltinProductIds.isValid(framePanelId)) result.put("framePanelId", framePanelId);
        }
    }

    private static RuntimeException catalogueNotFound(Locale locale, CatalogueView view) {
        var message = ApplicationCatalogueForm.notFoundMessage(locale);
        if (view == CatalogueView.RECORD || view == CatalogueView.BUILDER_HTTP_RECORD || view == CatalogueView.BUILDER_HTTP_METADATA)
            return new ResponseStatusException(HttpStatus.NOT_FOUND, message);
        // Delete descriptions need to distinguish the catalogue's masked 404 from other owner failures.
        return new OwnerRefusal(view == CatalogueView.DELETE_AVAILABILITY ? "APPLICATION_NOT_FOUND" : null, message);
    }

    private List<ApplicationPanelUse> catalogueEntries(JSONObject app, ApplicationSubject subject, boolean maintain, BuiltinPageKeys pageKeys) {
        if (maintain) return actualEntries(app, pageKeys);
        return enterableEntries(app, subject, pageKeys).toList();
    }

    private static boolean canEditEntries(JSONObject app, boolean maintain) {
        return maintain && panelManaged(app);
    }

    private static boolean canCopy(JSONObject app) {
        return app.getString("domainId") != null;
    }

    private JSONObject domainWideEntriesSummary(JSONObject app, ApplicationSubject subject, boolean maintain,
            BuiltinPageKeys pageKeys, Set<String> domainOpenEntries, Locale locale) {
        var appId = app.getString("id");
        var all = actualEntries(app, pageKeys);
        int openCount = 0;
        var visibleEntries = new ArrayList<JSONObject>();
        for (var entry : all) {
            var target = entryTarget(subject.actor.domainId(), appId, entry.id());
            boolean open = AuthorizationWildcards.matchingKeys(target).stream().anyMatch(domainOpenEntries::contains);
            if (open) openCount++;
            if (maintain || subject.decision(app, entry).allowed()) {
                String label = localizedText(entry.names(), locale);
                visibleEntries.add(JSONObject.of("id", entry.id(), "label", label != null ? label : entry.id(), "open", open));
            }
        }
        int totalCount = all.size();
        String state = totalCount > 0 && openCount == totalCount ? "all" : openCount > 0 ? "partial" : "none";
        return JSONObject.of("state", state, "openCount", openCount, "totalCount", totalCount, "entries", visibleEntries);
    }

    private JSONObject catalogueSummary(JSONObject app, boolean maintain, int entryCount, Map<String, String> ownerNames,
            Locale locale) {
        return catalogueSummary(app, maintain, entryCount, ownerNames, null, locale);
    }

    private JSONObject catalogueSummary(JSONObject app, boolean maintain, int entryCount, Map<String, String> ownerNames,
            JSONObject domainWide, Locale locale) {
        var id = app.getString("id");
        boolean builtin = app.getString("domainId") == null;
        var copy = GovernancePanelCopy.of(locale != null ? locale.toLanguageTag() : "en");
        String myPermissionLabel = maintain
                ? ObjectPermissionVocabulary.verbLabel(Verb.EDIT, copy)
                : copy.get("objectPerm.none");
        var summary = JSONObject.of("id", id, "names", app.getJSONObject("names"), "descriptions", app.getJSONObject("descriptions"),
            "icon", app.getString("icon"), "source", builtin ? "builtin" : "domain", "canMaintain", maintain,
            "myPermissionLabel", myPermissionLabel,
            "canEditEntries", canEditEntries(app, maintain), "canCopy", canCopy(app), "entryCount", entryCount,
            "allowStandalone", allowsStandalone(app), "allowSharing", allowsSharing(app), "category", app.getString("category"));
        if (domainWide != null) summary.put("domainWide", domainWide);
        if (app.get("updatedAt") instanceof Instant ts) summary.put("updatedAt", ts.toString());
        var ownerId = app.getString("ownerUserId");
        if (!builtin && ownerId != null && !ownerId.isBlank()) {
            var resolved = ownerNames.get(ownerId);
            summary.put("ownerName", resolved != null && !resolved.isBlank() ? resolved : ownerId);
        }
        return summary;
    }

    private static boolean matchesCatalogue(JSONObject app, String keyword) {
        return keyword.isEmpty() || app.getString("id").contains(keyword)
            || containsCatalogueText(app.getJSONObject("names"), keyword)
            || containsCatalogueText(app.getJSONObject("descriptions"), keyword);
    }

    private static boolean containsCatalogueText(JSONObject translations, String keyword) {
        return translations.values().stream()
            .anyMatch(value -> value instanceof String text && text.toLowerCase(Locale.ROOT).contains(keyword));
    }

    public JSONObject catalogueForm(ApplicationController.CatalogueFormRequest request, User user, Locale locale) {
        return catalogueForm(request, new ApplicationSubject(user), locale);
    }

    JSONObject catalogueForm(ApplicationController.CatalogueFormRequest request, SubjectContext subject, Locale locale) {
        return catalogueForm(request, catalogueSubject(subject), locale);
    }

    private JSONObject catalogueForm(ApplicationController.CatalogueFormRequest request, ApplicationSubject subject, Locale locale) {
        var form = new ApplicationCatalogueForm(locale);
        var target = request.target();
        if (target == null || request.section() == null) throw bad("A catalogue form section and target are required");
        if ("create".equals(request.section())) {
            if (subject.actor.domainId() == null) throw bad("A domain application draft is required");
            if ("object".equals(target.kind()) && "platform:Application".equals(target.objectType())) {
                validateId(target.primaryKey());
                var apps = all();
                var source = require(apps, target.primaryKey());
                boolean maintain = subject.canEdit(source);
                var pageKeys = new BuiltinPageKeys(apps);
                if (!maintain && !canEnter(source, subject, pageKeys))
                    throw new ResponseStatusException(HttpStatus.NOT_FOUND, ApplicationCatalogueForm.notFoundMessage(locale));
                if (!canCopy(source))
                    throw ApplicationRefusals.builtinCopyNotAllowed(locale);
                var newId = resolveCopyDraftId(request.values(), target.id());
                validateId(newId);
                if (!newId.startsWith("app-")) throw bad("A domain application requires an app- ID");
                var values = request.values() != null
                    ? request.values()
                    : buildCopyDraft(source, newId, subject, maintain, pageKeys);
                return form.create(newId, values, key -> pageKeys.localizedConflict(key, locale));
            }
            if (!"draft".equals(target.kind())) throw bad("A domain application draft is required");
            var id = target.id() == null ? "app-" + UUID.randomUUID() : target.id();
            validateId(id);
            if (!id.startsWith("app-")) throw bad("A domain application requires an app- ID");
            var pageKeys = new BuiltinPageKeys(all());
            return form.create(id, request.values(), key -> pageKeys.localizedConflict(key, locale));
        }

        if (!"object".equals(target.kind()) || !"platform:Application".equals(target.objectType()))
            throw bad("An application object target is required");
        validateId(target.primaryKey());
        var apps = all();
        var app = require(apps, target.primaryKey());
        subject.requireEdit(app);
        return switch (request.section()) {
            case "identity" -> form.identity(app, request.values());
            case "entries" -> {
                if (!panelManaged(app)) throw bad("Only panel applications can edit their entry table");
                var pageKeys = new BuiltinPageKeys(apps);
                yield form.entries(app, request.values(),
                    key -> pageKeys.localizedConflict(key, locale));
            }
            case "entry" -> {
                if (!panelManaged(app)) throw bad("Only panel applications can edit their entry table");
                var pageKeys = new BuiltinPageKeys(apps);
                yield form.entry(app, request.entryId(), request.values(),
                    key -> pageKeys.localizedConflict(key, locale));
            }
            default -> throw bad("Unknown application catalogue form section");
        };
    }

    private static String resolveCopyDraftId(JSONObject values, String targetId) {
        if (values != null) {
            if (values.get("entry") instanceof Map<?, ?> entry && entry.get("path") instanceof String path
                    && path.startsWith("/applications/app-")) {
                var candidate = path.substring("/applications/".length());
                if (!candidate.contains("/")) return candidate;
            }
            if (values.get("id") instanceof String id && id.startsWith("app-")) return id;
        }
        return targetId != null && !targetId.isBlank() ? targetId : "app-" + UUID.randomUUID();
    }

    private JSONObject buildCopyDraft(JSONObject source, String newId, ApplicationSubject subject, boolean maintain, BuiltinPageKeys pageKeys) {
        var sourceEntry = publicEntry(source);
        var sourceRoot = sourceEntry != null && sourceEntry.get("path") instanceof String p ? p : "";
        var eligibleUses = catalogueEntries(source, subject, maintain, pageKeys).stream()
            .filter(use -> use.panelEntry() && use.panelId() != null && !use.panelId().isBlank())
            .toList();
        var settings = source.getJSONObject("panelSettings");
        String copyFramePanelId = null;
        if (settings != null && settings.containsKey("framePanelId")) {
            var framePanelId = settings.getString("framePanelId");
            if (framePanelId != null && !framePanelId.isBlank() && (maintain || panelManaged(source) || BuiltinProductIds.isValid(framePanelId))) {
                copyFramePanelId = framePanelId;
            }
        }
        var plan = ApplicationRelocation.relocate(newId, sourceRoot, eligibleUses, copyFramePanelId, null, List.of(), List.of());
        var copiedUses = new ArrayList<JSONObject>();
        var usedGroupKeys = new HashSet<String>();
        for (var use : plan.panelUses()) {
            var entry = JSONObject.of(
                "id", use.id(),
                "pageKey", use.pageKey(),
                "panelId", use.panelId(),
                "path", use.path());
            entry.put("names", new JSONObject(use.names()));
            if (use.inMenu() != null) entry.put("inMenu", use.inMenu());
            if (use.descriptions() != null && !use.descriptions().isEmpty()) entry.put("descriptions", new JSONObject(use.descriptions()));
            if (use.icon() != null && !use.icon().isBlank()) entry.put("icon", use.icon());
            if (use.groupKey() != null && !use.groupKey().isBlank()) {
                entry.put("groupKey", use.groupKey());
                usedGroupKeys.add(use.groupKey());
            }
            if (use.inputs() != null && !use.inputs().isEmpty()) entry.put("inputs", JSONObject.from(use.inputs()));
            if (use.defaultAgent() != null) entry.put("defaultAgent", JSONObject.from(use.defaultAgent()));
            if (use.pageComposer() != null && !use.pageComposer().isBlank()) entry.put("pageComposer", use.pageComposer());
            copiedUses.add(entry);
        }
        var sourceGroups = source.getList("groups", Group.class);
        var copiedGroups = new ArrayList<JSONObject>();
        if (sourceGroups != null) {
            for (var group : sourceGroups) {
                if (maintain || usedGroupKeys.contains(group.key())) {
                    copiedGroups.add(JSONObject.of("key", group.key(), "names", new JSONObject(group.names()), "sort", group.sort()));
                }
            }
        }
        var names = source.getJSONObject("names") != null ? new JSONObject(source.getJSONObject("names")) : new JSONObject();
        var descriptions = source.getJSONObject("descriptions") != null ? new JSONObject(source.getJSONObject("descriptions")) : new JSONObject();
        var icon = source.getString("icon");
        if (icon == null || icon.isBlank()) icon = "pages";
        var draft = JSONObject.of(
            "declaration", JSONObject.of(
                "names", names,
                "descriptions", descriptions,
                "icon", icon,
                "groups", copiedGroups),
            "allowStandalone", allowsStandalone(source), "allowSharing", false,
            "entry", JSONObject.of("path", plan.entry().path(), "renderer", plan.entry().renderer()),
            "initialOpenEntryIds", plan.initialOpenEntryIds(),
            "panelUses", copiedUses);
        if (plan.framePanelId() != null) {
            draft.put("framePanelId", plan.framePanelId());
        }
        if (validCategory(source.getString("category"))) {
            draft.put("category", source.getString("category"));
        }
        if (settings != null && settings.containsKey("theme") && settings.get("theme") != null) {
            draft.put("theme", settings.get("theme"));
        }
        return draft;
    }

    /** Relocates an existing panel-application source for a new domain application using the single owner rule. */
    public ApplicationRelocation.Plan relocatePanelSource(String targetAppId, ApplicationController.RelocateSourceRequest body, User user) {
        if (user == null || user.getDomainId() == null) throw bad("A domain application requires an app- ID and domain");
        if (body == null || body.entry() == null || body.panelUses() == null) {
            throw bad("Source relocation requires entry and panelUses");
        }
        return ApplicationRelocation.relocate(
            targetAppId,
            body.entry().path(),
            body.panelUses(),
            body.framePanelId(),
            body.delivery(),
            body.ownedPanelIds(),
            body.ownedProjectionIds());
    }

    public ApplicationController.IdentityUpdate updateIdentity(String id, ApplicationController.IdentityUpdate update, User user) {
        return transactions.execute(tx -> {
            lockCatalog();
            var current = require(id);
            requireLocalWrite(current, user);
            new ApplicationSubject(user).requireSave();
            if (Boolean.TRUE.equals(update.allowSharing()) && !panelManaged(current))
                throw bad("Only panel applications can allow share links");
            var candidate = JSONObject.of("names", update.names(), "descriptions", update.descriptions(), "icon", update.icon());
            if (update.allowStandalone() != null) candidate.put("allowStandalone", update.allowStandalone());
            if (update.allowSharing() != null) candidate.put("allowSharing", update.allowSharing());
            var errors = ApplicationCatalogueForm.identityErrors(candidate);
            if (!errors.isEmpty()) throw bad(errors.getFirst().get("message").asText());
            requireIconChange(current, update.icon());
            boolean allowStandalone = update.allowStandalone() != null ? update.allowStandalone() : allowsStandalone(current);
            boolean allowSharing = update.allowSharing() != null ? update.allowSharing() : allowsSharing(current);
            db.update("UPDATE sys_application SET names=?::jsonb,descriptions=?::jsonb,icon=?,allow_standalone=?,allow_sharing=?,updated_at=now() WHERE id=? AND domain_id=?",
                JSON.toJSONString(update.names()), JSON.toJSONString(update.descriptions()), update.icon(), allowStandalone, allowSharing, id, user.getDomainId());
            return new ApplicationController.IdentityUpdate(update.names(), update.descriptions(), update.icon(), allowStandalone, allowSharing);
        });
    }

    private final class ApplicationSubject {
        private final VerifiedIdentity actor;
        private final VerifiedIdentity panelActor;
        private final Map<String, Decision> decisions = new HashMap<>();
        private final Map<String, Optional<PanelFacts>> panelCache = new HashMap<>();
        private SubjectContext context;
        private SubjectContext panelContext;
        private ObjectVisibilityRange panelUseRange;

        private ApplicationSubject(User user) {
            CredentialLimit limit;
            if (RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attributes) {
                var request = attributes.getRequest();
                if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null) {
                    limit = ignored -> false;
                } else if (false) {
                    // The MVC interceptor admits only the designated no-business-data endpoints.
                    limit = requestToDecide -> requestToDecide instanceof Entry;
                } else {
                    limit = CredentialLimit.UNRESTRICTED;
                }
            } else {
                limit = CredentialLimit.UNRESTRICTED;
            }
            this.actor = new VerifiedIdentity(user.getDomainId(), user.getId(), limit);
            String workbenchId = identity != null ? identity.workbenchSubjectId(user) : null;
            this.panelActor = workbenchId == null || workbenchId.equals(user.getId())
                ? this.actor : new VerifiedIdentity(user.getDomainId(), workbenchId, limit);
        }

        private ApplicationSubject(SubjectContext context) {
            this(context, context);
        }

        private ApplicationSubject(SubjectContext context, SubjectContext panelContext) {
            this.actor = context.identity();
            this.panelActor = panelContext.identity();
            this.context = context;
            this.panelContext = panelContext;
        }

        private SubjectContext context() {
            if (context == null)
                context = authorization.resolveSubject(actor);
            return context;
        }

        private SubjectContext panelContext() {
            if (panelContext == null) {
                panelContext = panelActor.equals(actor) ? context() : authorization.resolveSubject(panelActor);
            }
            return panelContext;
        }

        private ObjectVisibilityRange panelUseRange() {
            if (panelUseRange == null) {
                var ranges = authorization.readObjectRanges(panelContext(), Kind.PANEL, Set.of(Verb.USE));
                panelUseRange = ranges == null ? null : ranges.get(Verb.USE);
                if (panelUseRange == null) {
                    panelUseRange = new ObjectVisibilityRange(null, Set.of(), false);
                }
            }
            return panelUseRange;
        }

        private void preloadPanels(Collection<JSONObject> apps, BuiltinPageKeys pageKeys) {
            if (actor.domainId() == null || apps.isEmpty()) return;
            var missing = new LinkedHashSet<String>();
            for (var app : apps) {
                if (!inDomainId(app, actor.domainId())) continue;
                for (var use : actualEntries(app, pageKeys)) {
                    for (var panelId : entryPanels(app, use, null).ids()) {
                        if (!panelCache.containsKey(panelId)) missing.add(panelId);
                    }
                }
            }
            if (missing.isEmpty()) return;
            var found = panels.findPanels(actor.domainId(), missing);
            for (var id : missing) {
                panelCache.put(id, Optional.ofNullable(found == null ? null : found.get(id)));
            }
        }

        private PanelDecision panelDecision(String panelId) {
            if (panelId == null || panelId.isBlank()) return PanelDecision.UNAVAILABLE;
            var cached = panelCache.computeIfAbsent(panelId, id -> {
                var found = panels.findPanels(actor.domainId(), Set.of(id));
                return Optional.ofNullable(found == null ? null : found.get(id));
            });
            if (cached.isEmpty()) return PanelDecision.UNAVAILABLE;
            var panel = cached.get();
            boolean inScope = panel.builtin() || Objects.equals(panel.domainId(), actor.domainId());
            boolean usable = inScope && panelUseRange().admits(panel.id(), panel.ownerId(), panel.effectiveCoauthorIds());
            return usable ? PanelDecision.ALLOWED : PanelDecision.FORBIDDEN;
        }

        private boolean canEdit(JSONObject app) {
            return editableInDomain(app) && editDecision(app, null).allowed();
        }

        private boolean editableInDomain(JSONObject app) {
            return app.getString("domainId") != null && inDomainId(app, actor.domainId());
        }

        private Decision editDecision(JSONObject app, UUID installationId) {
            var target = applicationTarget(app);
            var facts = ownerFacts(app);
            return installationId == null
                ? authorization.decide(context(), new ObjectAccess(target, Verb.EDIT, facts))
                : authorization.decideEdit(context(), target, facts, installationId);
        }

        private void requireSave() {
            var save = authorization.decide(context(), ObjectSave.request(Kind.APPLICATION));
            if (!save.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, save.code(), save.reason(), save.params());
        }

        private void requireEdit(JSONObject app) {
            requireEdit(app, null);
        }

        private void requireEdit(JSONObject app, UUID installationId) {
            if (!editableInDomain(app)) throw denied();
            var decision = editDecision(app, installationId);
            if (!decision.allowed()) throw ApplicationRefusals.forbidden(decision.params());
        }

        private Decision decision(JSONObject app, ApplicationPanelUse entry) {
            var target = entryTarget(actor.domainId(), app.getString("id"), entry.id());
            return decisions.computeIfAbsent(target.id(),
                    key -> authorization.decideRegisteredApplicationEntry(context(), new Entry(target, ownerFacts(app))));
        }

        private void require(JSONObject app, ApplicationPanelUse entry) {
            var result = decision(app, entry);
            if (!result.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, result.code(), result.reason(), result.params());
        }
    }

    public static OwnerFacts ownerFacts(JSONObject app) {
        if (app == null || app.getString("domainId") == null) return null;
        String ownerId = app.getString("ownerUserId");
        return new OwnerFacts(ownerId == null || ownerId.isBlank() ? null : ownerId,
                DefinitionState.PUBLISHED, app.getList("coauthorIds", String.class));
    }

    /** Returns application owner facts only when {@code entryId} is a currently registered domain entry. */
    public OwnerFacts entryOwnerFacts(String domainId, String entryId) {
        if (domainId == null || domainId.isBlank() || entryId == null) return null;
        int slash = entryId.indexOf('/');
        if (slash <= 0 || slash == entryId.length() - 1) return null;
        String applicationId = entryId.substring(0, slash);
        String useId = entryId.substring(slash + 1);
        var apps = applicationsInDomain(domainId);
        var app = apps.stream()
                .filter(candidate -> applicationId.equals(candidate.getString("id"))
                        && domainId.equals(candidate.getString("domainId")))
                .findFirst()
                .orElse(null);
        if (app == null) return null;
        var pageKeys = new BuiltinPageKeys(apps);
        boolean registered = actualEntries(app, pageKeys).stream().anyMatch(entry -> useId.equals(entry.id()));
        return registered ? ownerFacts(app) : null;
    }

    public static ObjectTarget entryTarget(String domainId, String applicationId, String useId) {
        return new ObjectTarget(domainId, Kind.ENTRY, ApplicationEntryEvents.entryId(applicationId, useId));
    }

    static boolean validEntryKey(String key) {
        return key != null && !key.isBlank() && key.indexOf('/') == -1;
    }

    static final String LEGACY_ENTRY_KEY = "main";

    private static List<ApplicationPanelUse> actualEntries(JSONObject app, BuiltinPageKeys pageKeys) {
        if (!hasAssignedPanelPaths(app)) return List.of();
        var entry = app.getJSONObject("entry");
        var uses = pageKeys.activeUses(app);
        var entryKey = entry.getString("entryKey");
        if (entryKey == null || panelManaged(app)) return uses;
        var home = entry.getString("home");
        if (!uses.isEmpty() && (home == null || uses.stream().anyMatch(use -> use.id().equals(entryKey)
                || use.path().equals(home)))) return uses;
        var pageKey = entry.getString("pageKey");
        if (pageKey == null) pageKey = entryKey;
        var nativeEntry = new ApplicationPanelUse(entryKey, pageKey, null, home == null ? entry.getString("path") : home,
            null, app.getObject("names", new TypeReference<Map<String, String>>() {}),
            null, null, null, null, ApplicationPanelUse.NATIVE_KIND);
        var entries = new ArrayList<>(uses);
        entries.add(nativeEntry);
        return entries;
    }

    record EntryPanels(String frame, String content) {
        List<String> ids() {
            if (frame == null) return List.of();
            return content == null || frame.equals(content) ? List.of(frame) : List.of(frame, content);
        }
    }

    static EntryPanels entryPanels(JSONObject app, ApplicationPanelUse use, String contentOverride) {
        return entryPanels(admissionFrameId(app), use, contentOverride);
    }

    static String admissionFrameId(JSONObject app) {
        return hasPanelUseRegistration(app) ? entryFramePanelId(app) : null;
    }

    static EntryPanels entryPanels(String frame, ApplicationPanelUse use, String contentOverride) {
        if (frame == null) return new EntryPanels(null, null);
        var content = use.panelEntry() ? use.panelId()
            : use.frameConversationEntry() ? BuiltinProductIds.PLATFORM_CONVERSATION_PANEL_ID : null;
        return new EntryPanels(frame, contentOverride == null ? content : contentOverride);
    }

    /** Single owner determination of whether the current reader can open one application entry. */
    private EntryOpenDecision openEntryDecision(JSONObject app, ApplicationPanelUse use, ApplicationSubject subject) {
        return openEntryDecision(app, use, null, subject);
    }

    /** Single owner determination of whether the current reader can open one application entry, optionally with an overridden content panel. */
    private EntryOpenDecision openEntryDecision(JSONObject app, ApplicationPanelUse use, String contentPanelOverride,
                                                ApplicationSubject subject) {
        if (subject.actor.domainId() == null || !inDomainId(app, subject.actor.domainId())) {
            return EntryOpenDecision.forbidden("ENTRY_FORBIDDEN", "Application access denied");
        }
        var enter = subject.decision(app, use);
        if (!enter.allowed()) {
            return new EntryOpenDecision(false, false, enter.code(), enter.reason(), enter.params());
        }
        for (var panelId : entryPanels(app, use, contentPanelOverride).ids()) {
            var decision = subject.panelDecision(panelId);
            if (decision != PanelDecision.ALLOWED) {
                return decision == PanelDecision.UNAVAILABLE
                    ? EntryOpenDecision.unavailable("PRODUCT_UNAVAILABLE", "Current product definition not found")
                    : new EntryOpenDecision(false, false, "OBJECT_FORBIDDEN", "The panel cannot be used",
                        ObjectPermissionVocabulary.permissionParams(Kind.PANEL, Verb.USE, LocaleContextHolder.getLocale()));
            }
        }
        return EntryOpenDecision.ALLOWED;
    }

    public EntryOpenDecision admitRegisteredEntry(String entryId, SubjectContext context) {
        var subject = catalogueSubject(context);
        var apps = applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        for (var app : apps) {
            for (var use : actualEntries(app, pageKeys)) {
                if (ApplicationEntryEvents.entryId(app.getString("id"), use.id()).equals(entryId)) {
                    return openEntryDecision(app, use, subject);
                }
            }
        }
        return EntryOpenDecision.unavailable("ENTRY_NOT_FOUND", "Application entry not found");
    }

    /** Admits a registered panel entry with the same openability rule used by navigation, menus, and entry opening. */
    public EntryOpenDecision admitOpenableEntry(String applicationId, String useId, SubjectContext context) {
        return admitOpenableEntry(applicationId, useId, null, context);
    }

    /** Admits a registered panel entry (or caller-supplied content panel override, such as personal home) using the single openability rule. */
    public EntryOpenDecision admitOpenableEntry(String applicationId, String useId, String overridePanelId, SubjectContext context) {
        var subject = catalogueSubject(context);
        var apps = applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        var app = apps.stream().filter(item -> applicationId.equals(item.getString("id"))).findFirst().orElse(null);
        if (app == null) {
            return EntryOpenDecision.unavailable("PANEL_ENTRY_NOT_FOUND", "Panel entry not found");
        }
        ApplicationPanelUse use;
        try {
            use = declaredPanelEntry(app, useId, pageKeys);
        } catch (ResponseStatusException e) {
            if (e.getStatusCode().value() == 404) {
                return EntryOpenDecision.unavailable("PANEL_ENTRY_NOT_FOUND", "Panel entry not found");
            }
            throw e;
        }
        subject.preloadPanels(List.of(app), pageKeys);
        return openEntryDecision(app, use, overridePanelId, subject);
    }

    public record PanelPlacementAdmission(PanelReadRegistration registration, EntryOpenDecision decision) {}

    /** Request-local view of registered panel placements admitted by the single entry-openability rule. */
    public BiFunction<String, String, PanelPlacementAdmission> panelPlacementAdmissions(SubjectContext context) {
        var subject = catalogueSubject(context);
        var apps = applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        var preloadedApps = new HashSet<String>();
        var cache = new java.util.concurrent.ConcurrentHashMap<List<String>, PanelPlacementAdmission>();
        return (applicationId, useId) -> cache.computeIfAbsent(List.of(applicationId, useId), ignored -> {
            var app = apps.stream().filter(item -> applicationId.equals(item.getString("id"))).findFirst().orElse(null);
            if (app == null) {
                return new PanelPlacementAdmission(null, EntryOpenDecision.unavailable("PANEL_ENTRY_NOT_FOUND", "Panel entry not found"));
            }
            ApplicationPanelUse use;
            try {
                use = declaredPanelEntry(app, useId, pageKeys);
            } catch (ResponseStatusException e) {
                if (e.getStatusCode().value() == 404) {
                    return new PanelPlacementAdmission(null, EntryOpenDecision.unavailable("PANEL_ENTRY_NOT_FOUND", "Panel entry not found"));
                }
                throw e;
            }
            synchronized (subject) {
                if (preloadedApps.add(applicationId)) {
                    subject.preloadPanels(List.of(app), pageKeys);
                }
                var registration = new PanelReadRegistration(applicationId, use, entryFramePanelId(app), includePlatformAgentsInChat(app));
                return new PanelPlacementAdmission(registration, openEntryDecision(app, use, subject));
            }
        });
    }

    private Stream<ApplicationPanelUse> enterableEntries(JSONObject app, ApplicationSubject subject, BuiltinPageKeys pageKeys) {
        if (subject.actor.domainId() == null || !inDomainId(app, subject.actor.domainId())) return Stream.empty();
        subject.preloadPanels(List.of(app), pageKeys);
        return actualEntries(app, pageKeys).stream().filter(entry -> openEntryDecision(app, entry, subject).allowed());
    }

    private List<ApplicationPanelUse> admittedEntries(JSONObject app, ApplicationSubject subject, BuiltinPageKeys pageKeys) {
        return enterableEntries(app, subject, pageKeys).toList();
    }

    private boolean canEnter(JSONObject app, ApplicationSubject subject, BuiltinPageKeys pageKeys) {
        return enterableEntries(app, subject, pageKeys).findFirst().isPresent();
    }

    private boolean canViewCatalogue(JSONObject app, ApplicationSubject subject, BuiltinPageKeys pageKeys, boolean maintain) {
        return maintain || canEnter(app, subject, pageKeys);
    }

    public boolean canEnter(String id, User user) {
        var apps = all();
        return canEnter(require(apps, id), new ApplicationSubject(user), new BuiltinPageKeys(apps));
    }

    public List<JSONObject> scheduleTargets(User user) {
        return scheduleTargets(new ApplicationSubject(user));
    }

    List<JSONObject> scheduleTargets(SubjectContext subject) {
        return scheduleTargets(catalogueSubject(subject));
    }

    private List<JSONObject> scheduleTargets(ApplicationSubject subject) {
        var apps = applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        return apps.stream().filter(app -> app.getString("scheduleAdapter") != null).map(app -> {
            var row = new JSONObject(app);
            row.put("entryAvailable", canEnter(app, subject, pageKeys));
            return row;
        }).toList();
    }

    JSONObject proxyApplication(String id, User user) {
        var apps = applicationsInDomain(user.getDomainId());
        var app = apps.stream().filter(a -> id.equals(a.getString("id"))).findFirst().orElseThrow(ApplicationCatalog::denied);
        if (!List.of("hosted", "connected").contains(app.getString("kind"))) throw denied();
        var entries = actualEntries(app, new BuiltinPageKeys(apps));
        if (entries.size() != 1 || user.getDomainId() == null) throw denied();
        new ApplicationSubject(user).require(app, entries.getFirst());
        return app;
    }

    public void updateIcon(String id, String icon, User user) {
        transactions.executeWithoutResult(tx -> {
            lockCatalog();
            var app = require(id);
            requireLocalWrite(app, user);
            new ApplicationSubject(user).requireSave();
            if (icon == null) throw bad("An application icon is required");
            requireIconChange(app, icon);
            db.update("UPDATE sys_application SET icon=?,updated_at=now() WHERE id=?", icon, id);
        });
    }

    private static String changedIcon(JSONObject application, String icon) {
        return application != null && Objects.equals(application.getString("icon"), icon) ? null : icon;
    }

    private static List<ApplicationPanelUse> withChangedIcons(JSONObject old, List<ApplicationPanelUse> uses) {
        if (old == null) return uses;
        var priorIcons = new HashMap<String, String>();
        var priorUses = old.getList("panelUses", ApplicationPanelUse.class);
        if (priorUses != null) {
            for (var prior : priorUses) {
                if (prior.icon() != null) priorIcons.put(prior.id(), prior.icon());
            }
        }
        return uses.stream().map(use -> use.icon() != null && Objects.equals(priorIcons.get(use.id()), use.icon())
            ? new ApplicationPanelUse(use.id(), use.pageKey(), use.panelId(), use.path(),
                use.defaultAgent(), use.names(), use.descriptions(), use.inputs(), use.groupKey(), null, use.kind(), use.pageComposer(), use.inMenu())
            : use).toList();
    }

    private void requireIconChange(JSONObject application, String icon) {
        var changed = changedIcon(application, icon);
        if (changed != null && !icons.contains(changed))
            throw bad("Unknown application icon '" + changed + "'.");
    }
    public JSONObject view(String id, User user) {
        var apps = all();
        return view(require(apps, id), user, new BuiltinPageKeys(apps));
    }

    public JSONObject view(JSONObject app, User user) {
        return view(app, user, new BuiltinPageKeys(all()));
    }

    private JSONObject view(JSONObject app, User user, BuiltinPageKeys pageKeys) {
        var subject = new ApplicationSubject(user);
        var admitted = admittedEntries(app, subject, pageKeys);
        if (admitted.isEmpty()) throw denied();
        if (!hasPanelUseRegistration(app)) return summaryView(app, pageKeys, admitted);
        var result = summaryView(app, pageKeys, admitted);
        result.put("entry", publicEntry(app, admitted));
        result.put("panelUses", admitted);
        return result;
    }

    private static JSONObject summaryView(JSONObject app, BuiltinPageKeys pageKeys, List<ApplicationPanelUse> admitted) {
        var result = new JSONObject(app);
        result.remove("coauthorIds");
        result.remove("includePlatformAgentsInChat");
        result.put("entry", publicEntry(app, admitted));
        result.put("entryPaths", admitted.stream().map(ApplicationPanelUse::path).toList());
        result.put("singleEntry", singleEntry(app, pageKeys));
        result.put("allowStandalone", allowsStandalone(app));
        result.put("allowSharing", allowsSharing(app));
        var settings = app.getJSONObject("panelSettings");
        result.remove("panelSettings");
        result.remove("panelUses");
        String resolvedFrame = null;
        if (settings != null && settings.containsKey("framePanelId")) {
            var framePanelId = settings.getString("framePanelId");
            if (panelManaged(app) || BuiltinProductIds.isValid(framePanelId)) resolvedFrame = framePanelId;
        }
        if (resolvedFrame != null) result.put("framePanelId", resolvedFrame);
        else if (panelManaged(app)) result.put("framePanelId", DEFAULT_FRAME_PANEL_ID);
        return result;
    }

    private static JSONObject publicEntry(JSONObject app, List<ApplicationPanelUse> admitted) {
        var entry = publicEntry(app);
        if (hasPanelUseRegistration(app)) {
            if (admitted.isEmpty()) {
                entry.remove("home");
                entry.remove("entryKey");
                return entry;
            }
            var home = entry.getString("home");
            if (home == null) home = entry.getString("path");
            var requestedHome = home;
            var selected = admitted.stream().filter(use -> use.path().equals(requestedHome)).findFirst()
                .orElseGet(() -> admitted.stream().filter(ApplicationPanelUse::appearsInMenu).findFirst().orElse(admitted.getFirst()));
            entry.put("home", selected.path());
            entry.put("entryKey", selected.id());
        }
        return entry;
    }

    private static JSONObject publicEntry(JSONObject app) {
        var entry = new JSONObject(app.getJSONObject("entry"));
        entry.remove("upstream");
        entry.remove("upstreamPrefix");
        return entry;
    }

    /** Reconcile a service's complete builtin collection; retired builtins of that service are removed with their grants. */
    public void reconcileBuiltins(String service, List<Builtin> declarations) {
        transactions.executeWithoutResult(tx -> {
            lockCatalog();
            var keep = JSON.toJSONString(declarations.stream().map(Builtin::id).toList());
            var retiredIds = db.queryForList("""
                SELECT id FROM sys_application
                WHERE owner_service=? AND domain_id IS NULL AND kind IN ('native','link')
                  AND id NOT IN (SELECT jsonb_array_elements_text(?::jsonb))
                ORDER BY id
                """, String.class, service, keep);
            db.update("""
                DELETE FROM sys_application
                WHERE owner_service=? AND domain_id IS NULL AND kind IN ('native','link')
                  AND id NOT IN (SELECT jsonb_array_elements_text(?::jsonb))
                """, service, keep);
            builtins(service, declarations);
            for (var retiredId : retiredIds) {
                access.retireBuiltin(retiredId);
            }
        });
    }
    public void builtins(String service, List<Builtin> declarations) {
        transactions.executeWithoutResult(tx -> {
            lockCatalog();
            for (var d : declarations) {
                validateId(d.id());
                var raw = access.extendBuiltinDeclaration(d.id(), d.declaration());
                validate(raw);
                var declaration = new Declaration(raw.names(), raw.descriptions(), raw.icon(), raw.groups(),
                    raw.includePlatformAgentsInChat(), ApplicationPanelUse.canonical(raw.panelUses(), true));
                if (!List.of("native","link").contains(d.kind()) || !List.of("top","shortcuts","builders","apps","bottom").contains(d.rail())
                    || !validCategory(d.category()))
                    throw bad("Invalid built-in application");
                var old = all().stream().filter(a -> d.id().equals(a.getString("id"))).findFirst();
                if (old.isPresent() && (!service.equals(old.get().getString("ownerService")) || old.get().getString("domainId") != null))
                    throw denied();
                for (var use : declaration.panelUses())
                    if (use.panelEntry() && !BuiltinProductIds.isValid(use.panelId()))
                        throw bad("Built-in application entry " + use.pageKey() + " must reference a platform panel: " + use.panelId());
                if (d.framePanelId() != null && !BuiltinProductIds.isValid(d.framePanelId()))
                    throw bad("Built-in application " + d.id() + " framePanelId must reference a platform panel: " + d.framePanelId());
                if (d.entry() == null || !(d.entry().get("path") instanceof String path) || path.isBlank())
                    throw bad("A built-in requires an entry path");
                var root = builtinPanelRoot(d.entry());
                if ((root != null && inAssignedSpace(root)) || declaration.panelUses().stream().anyMatch(use -> inAssignedSpace(use.path())))
                    throw bad("Built-in applications cannot occupy the assigned application space");
                var entryKey = d.entry().get("entryKey");
                if ((entryKey != null || declaration.panelUses().isEmpty())
                        && (!(entryKey instanceof String key) || !validEntryKey(key)))
                    throw bad("A native or link entry requires a valid entry.entryKey");
                validateUseGroups(declaration.panelUses(), declaration.groups());
                validateMappings(d.id(), null, d.entry(), declaration.panelUses());
                var panelSettings = d.framePanelId() != null ? JSONObject.of("framePanelId", d.framePanelId()) : new JSONObject();
                save(d.id(), null, service, null, d.kind(), d.rail(), d.category(), d.sort(), d.entry(), d.scheduleAdapter(), null,
                    declaration, panelSettings, d.allowsStandalone(), d.allowsSharing());
            }
            var apps = all();
            new BuiltinPageKeys(apps).reportConflicts(apps,
                Set.copyOf(declarations.stream().map(Builtin::id).toList()));
        });
    }
    public JSONObject connected(String id, Declaration declaration, String upstream, String upstreamPrefix, User user) {
        var allowed = upstreams.getJSONArray(user.getDomainId());
        if (allowed == null || !allowed.contains(upstream)) throw bad("Upstream is not allowed in this domain");
        if (upstreamPrefix == null || !upstreamPrefix.matches("/(?:[a-zA-Z0-9_-]+/)*"))
            throw bad("Invalid upstream prefix");
        return transactions.execute(tx -> {
            var result = userApplication(id, declaration, user);
            db.update("UPDATE sys_application SET entry=entry || ?::jsonb WHERE id=?",
                JSONObject.of("upstream", upstream, "upstreamPrefix", upstreamPrefix).toJSONString(), id);
            return result;
        });
    }
    private JSONObject userApplication(String id, Declaration declaration, User user) {
        validateId(id); validate(declaration);
        if (!declaration.panelUses().isEmpty()) throw bad("Use the panel application registration for panel relations");
        if (!id.startsWith("app-") || user.getDomainId() == null) throw bad("A user application requires an app- ID and domain");
        return transactions.execute(tx -> {
            lockCatalog();
            var old = all().stream().filter(a -> id.equals(a.getString("id"))).findFirst();
            if (old.isPresent()) {
                var a = old.get();
                if (panelManaged(a)) throw bad("A panels application cannot use legacy publication");
                if (!"connected".equals(a.getString("kind"))) throw denied();
                requireLocalWrite(a, user);
            } else {
                var subject = new ApplicationSubject(user);
                var decision = authorization.decide(subject.context(), new Management(ApplicationController.CONNECT_APPLICATION));
                if (!decision.allowed()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
            }
            requireIconChange(old.orElse(null), declaration.icon());
            String owner = old.isEmpty() ? user.getId() : old.get().getString("ownerUserId");
            boolean allowStandalone = old.map(ApplicationCatalog::allowsStandalone).orElse(true);
            boolean allowSharing = old.map(ApplicationCatalog::allowsSharing).orElse(false);
            String path="/apps/"+id+"/";
            var entryKey = old.map(app -> app.getJSONObject("entry").getString("entryKey")).orElse(LEGACY_ENTRY_KEY);
            save(id, user.getDomainId(), "data-engine", owner, "connected", "apps", "business", 100,
                JSONObject.of("path", path, "entryKey", entryKey), null, null, declaration, new JSONObject(), allowStandalone, allowSharing);
            return JSONObject.of("applicationId", id, "entryPath", path);
        });
    }
    static void validateUseGroups(List<ApplicationPanelUse> uses, List<Group> groups) {
        var keys = new HashSet<>(groups.stream().map(Group::key).toList());
        for (var use : uses) {
            if (use.groupKey() != null && !keys.contains(use.groupKey()))
                throw ApplicationRefusals.entryGroupUnknown(use.id(), use.groupKey());
        }
    }

    private void save(String id, String domain, String service, String owner, String kind, String rail, String category, int sort,
                      JSONObject entry, String adapter, String releaseId, Declaration d, JSONObject panelSettings,
                      boolean allowStandalone, boolean allowSharing) {
        save(id, domain, service, owner, List.of(), kind, rail, category, sort, entry, adapter, releaseId, d,
            panelSettings, allowStandalone, allowSharing);
    }

    private void save(String id, String domain, String service, String owner, List<String> coauthorIds, String kind, String rail, String category, int sort,
                      JSONObject entry, String adapter, String releaseId, Declaration d, JSONObject panelSettings,
                      boolean allowStandalone, boolean allowSharing) {
        db.update("""
            INSERT INTO sys_application(id,domain_id,owner_service,owner_user_id,coauthor_ids,kind,names,descriptions,icon,rail,category,sort,entry,schedule_adapter,release_id,groups,entry_path,panel_uses,panel_settings,allow_standalone,allow_sharing,include_platform_agents_in_chat,updated_at)
            VALUES(?,?,?,?,?::jsonb,?,?::jsonb,?::jsonb,?,?,?,?,?::jsonb,?,?,?::jsonb,?,?::jsonb,?::jsonb,?,?,?,now()) ON CONFLICT(id) DO UPDATE SET
            names=excluded.names,descriptions=excluded.descriptions,icon=excluded.icon,rail=excluded.rail,category=excluded.category,sort=excluded.sort,
            entry=excluded.entry,schedule_adapter=excluded.schedule_adapter,
            release_id=excluded.release_id,groups=excluded.groups,entry_path=excluded.entry_path,panel_uses=excluded.panel_uses,panel_settings=excluded.panel_settings,allow_standalone=excluded.allow_standalone,allow_sharing=excluded.allow_sharing,include_platform_agents_in_chat=excluded.include_platform_agents_in_chat,updated_at=now()
            WHERE sys_application.domain_id IS NOT NULL OR
                (sys_application.names, sys_application.descriptions, sys_application.icon, sys_application.rail,
                 sys_application.category, sys_application.sort, sys_application.entry, sys_application.schedule_adapter,
                 sys_application.release_id, sys_application.groups, sys_application.entry_path, sys_application.panel_uses,
                 sys_application.panel_settings, sys_application.allow_standalone, sys_application.allow_sharing, sys_application.include_platform_agents_in_chat)
                IS DISTINCT FROM
                (excluded.names, excluded.descriptions, excluded.icon, excluded.rail,
                 excluded.category, excluded.sort, excluded.entry, excluded.schedule_adapter,
                 excluded.release_id, excluded.groups, excluded.entry_path, excluded.panel_uses,
                 excluded.panel_settings, excluded.allow_standalone, excluded.allow_sharing, excluded.include_platform_agents_in_chat)
            """, id,domain,service,owner,JSON.toJSONString(coauthorIds == null ? List.of() : coauthorIds),kind,JSON.toJSONString(d.names()),JSON.toJSONString(d.descriptions()),d.icon(),rail,category,sort,
            entry.toJSONString(),adapter,releaseId,JSON.toJSONString(d.groups()),entry.getString("path"),JSON.toJSONString(d.panelUses(), JSONWriter.Feature.WriteMapNullValue),panelSettings.toJSONString(),allowStandalone,allowSharing,d.includePlatformAgentsInChat());
    }

    public void updateCoauthors(String id, String domainId, List<String> coauthorIds) {
        db.update("UPDATE sys_application SET coauthor_ids = ?::jsonb, updated_at = now() WHERE id = ? AND domain_id = ?",
                JSON.toJSONString(coauthorIds == null ? List.of() : coauthorIds), id, domainId);
    }

    public boolean canEditDomainApp(String domainId, String appId, SubjectContext subject) {
        return find(appId)
                .filter(app -> domainId.equals(app.getString("domainId")))
                .map(app -> authorization.decide(subject.asJavaUser(),
                        new ObjectAccess(applicationTarget(app), Verb.EDIT, ownerFacts(app))).allowed())
                .orElse(false);
    }
    public static void validateId(String id) {
        if (id == null || !id.matches("[a-z][a-z0-9-]{0,63}")) throw bad("Invalid application ID");
    }
    static void validate(Declaration d) {
        if (d == null || !validLocalizedNames(d.names())
            || d.descriptions() == null || d.icon() == null || d.icon().length() > ApplicationCatalogueForm.ICON_MAX_LENGTH
            || d.groups() == null) throw ApplicationRefusals.declarationInvalid();
        Set<String> groups = new HashSet<>();
        for (var group : d.groups()) {
            if (group.key() == null || !validLocalizedNames(group.names()) || !groups.add(group.key())) throw ApplicationRefusals.groupInvalid();
        }
    }

    public static boolean panelManaged(JSONObject app) {
        return "panels".equals(app.getJSONObject("entry").getString("renderer"));
    }
    private static void validatePageKeys(List<JSONObject> applications, BuiltinPageKeys pageKeys) {
        var panelPages = new HashSet<String>();
        for (var app : applications)
            for (var use : pageKeys.activeUses(app))
                if (!panelPages.add(use.pageKey())) throw ApplicationRefusals.pageKeyConflict(use.pageKey());
    }

    private void validateMappings(String id, String domain, JSONObject entry, List<ApplicationPanelUse> panelUses) {
        var apps = new ArrayList<>(all().stream().filter(app -> !id.equals(app.getString("id"))).toList());
        apps.add(JSONObject.of("id", id, "domainId", domain, "kind", domain == null ? "native" : "product", "entry", entry,
            "panelUses", panelUses));
        var pageKeys = new BuiltinPageKeys(apps);
        if (domain != null) {
            for (var use : panelUses) {
                if (pageKeys.isReserved(use.pageKey())) throw ApplicationRefusals.pageKeyReserved(use.pageKey());
            }
        }
        var domains = new HashSet<String>(); domains.add(domain);
        for (var app : apps) domains.add(app.getString("domainId"));
        for (var scope : domains) {
            var visible = apps.stream().filter(app -> app.getString("domainId") == null || Objects.equals(scope, app.getString("domainId"))).toList();
            validatePageKeys(visible, pageKeys);
            validatePanelPaths(visible, pageKeys);
        }
    }
    private static String builtinPanelRoot(JSONObject entry) {
        var path = entry.getString("path");
        return path.startsWith("/") && !path.equals("/") ? ApplicationPanelUse.canonicalPath(path) : null;
    }

    private static void validatePanelPaths(List<JSONObject> applications, BuiltinPageKeys pageKeys) {
        var roots = new HashMap<String, String>();
        for (var app : applications) {
            var kind = app.getString("kind");
            if (app.getString("domainId") != null || !("native".equals(kind) || "link".equals(kind))) continue;
            var root = builtinPanelRoot(app.getJSONObject("entry"));
            if (root != null) roots.put(app.getString("id"), root);
        }
        var paths = new HashSet<String>();
        for (var app : applications) {
            if (!hasAssignedPanelPaths(app)) continue;
            for (var use : pageKeys.activeUses(app)) {
                if (!paths.add(use.path())) throw ApplicationRefusals.entryPathConflict(use.path());
                for (var root : roots.entrySet())
                    if (!root.getKey().equals(app.getString("id")) && !inAssignedSpace(use.path()) && ApplicationPanelUse.under(use.path(), root.getValue()))
                        throw ApplicationRefusals.entryPathReserved(use.path());
            }
        }
    }

    public PanelUsers panelUsesByPanel(String domainId, String panelId) {
        return panelUsesByPanel(domainId, panelId, false);
    }

    public PanelUsers panelUsesByPanel(String domainId, String panelId, boolean allDomains) {
        var applications = allDomains ? all() : applicationsInDomain(domainId);
        var entries = applications.stream().filter(ApplicationCatalog::isPanelSkillApplication)
            .flatMap(app -> app.getList("panelUses", ApplicationPanelUse.class).stream()
                .filter(use -> use.panelEntry() && panelId.equals(use.panelId()))
                .map(use -> new PanelUseLocation(app.getString("id"), applicationNames(app), use.id(), use.path())))
            .toList();
        var frames = applications.stream().filter(app -> panelId.equals(entryFramePanelId(app)))
            .map(app -> new PanelFrameUse(app.getString("id"), applicationNames(app))).toList();
        return new PanelUsers(entries, frames);
    }

    private static Map<String, String> applicationNames(JSONObject app) {
        return app.getObject("names", new TypeReference<Map<String, String>>() {});
    }

    public boolean ownsEntry(String domainId, String entryId) {
        return registeredEntryIds(domainId, Set.of(entryId)).contains(entryId);
    }

    /**
     * Where an application sits in the platform rail. Only the platform's own (native) applications have the fixed place
     * their declaration gives; every other application reaches the rail only through the domain's defaults or a reader's
     * favorites. The catalog reports this position, so every reader of the catalog places applications alike.
     */
    static String railPlacement(String kind, String rail) {
        return "native".equals(kind) ? rail : "shortcuts";
    }

    /** Whether the application exists in the domain and reaches the rail only through defaults or favorites. */
    public boolean railShortcut(String domainId, String id) {
        return applicationsInDomain(domainId).stream()
                .anyMatch(app -> id.equals(app.getString("id")) && "shortcuts".equals(app.getString("rail")));
    }

    public Set<String> registeredApplicationIds(String domainId, Set<String> keys) {
        return applicationsInDomain(domainId).stream().map(app -> app.getString("id"))
                .filter(keys::contains).collect(java.util.stream.Collectors.toUnmodifiableSet());
    }

    public Set<String> registeredEntryIds(String domainId, Set<String> entryIds) {
        return entriesInDomain(domainId).stream().flatMap(application -> {
            var appId = application.application().getString("id");
            return application.entries().stream().map(entry -> ApplicationEntryEvents.entryId(appId, entry.id()));
        }).filter(entryIds::contains).collect(java.util.stream.Collectors.toUnmodifiableSet());
    }

    public void deleteDomainApplication(String id, User user) {
        deleteDomainApplication(id, user, null);
    }

    void deleteDomainApplication(String id, User user, UUID writingInstallationId) {
        transactions.executeWithoutResult(tx -> {
            lockCatalog();
            var app = require(id);
            requireDomainMaintainer(app, user, writingInstallationId);
            access.requireProductWrite(app, writingInstallationId);
            lockEntryEventStream();
            access.retire(app);
            access.retireApplicationEntries(user.getDomainId(), id);
            ApplicationEntryEvents.append(db, user.getDomainId(), user.getId(), ApplicationEntryEvents.roots(app), Map.of());
            db.update("UPDATE governed_product_object SET owner_app_id = NULL, updated_at = now() WHERE domain_id = ? AND owner_app_id = ?",
                user.getDomainId(), id);
            // The entry table is stored in this application row.
            db.update("DELETE FROM sys_application WHERE id=? AND domain_id=?", id, user.getDomainId());
        });
    }

    public static ObjectTarget applicationTarget(JSONObject app) {
        return new ObjectTarget(app.getString("domainId"), Kind.APPLICATION, app.getString("id"));
    }

    void requireDomainMaintainer(JSONObject app, User user) {
        new ApplicationSubject(user).requireEdit(app);
    }

    void requireDomainMaintainer(JSONObject app, User user, UUID installationId) {
        new ApplicationSubject(user).requireEdit(app, installationId);
    }

    void requireAppBuilderAccess(User user) {
        var caller = new ApplicationSubject(user);
        var apps = applicationsInDomain(user.getDomainId());
        var pageKeys = new BuiltinPageKeys(apps);
        if (apps.stream().filter(app -> "app-builder".equals(app.getString("id")))
                .noneMatch(app -> !admittedEntries(app, caller, pageKeys).isEmpty())) {
            throw denied();
        }
    }

    public void requireLocalWrite(String id, User user) {
        requireLocalWrite(require(id), user);
    }

    private void requireLocalWrite(JSONObject app, User user) {
        requireDomainMaintainer(app, user);
        access.requireProductWrite(app, null);
    }

    public boolean legacyMaintenance(String id, User user) {
        var app = require(id);
        requireDomainMaintainer(app, user);
        return !panelManaged(app);
    }

    public JSONObject resolveEntry(String path, User user) {
        return resolveEntryByPath(path, new ApplicationSubject(user), false);
    }

    public JSONObject openPanelEntry(String path, String applicationId, String useId, SubjectContext context) {
        var subject = catalogueSubject(context);
        return path != null ? resolveEntryByPath(path, subject, true)
            : resolveEntryById(applicationId, useId, subject, true);
    }

    private JSONObject resolveEntryByPath(String path, ApplicationSubject subject, boolean opening) {
        var canonical = ApplicationPanelUse.canonicalPath(path);
        var apps = applicationsInDomain(subject.actor.domainId());
        var pageKeys = new BuiltinPageKeys(apps);
        for (var app : apps) {
            var declared = actualEntries(app, pageKeys).stream()
                .filter(use -> canonical.equals(pathWithoutQuery(use.path()))).findFirst();
            if (declared.isPresent()) return resolveDeclaredEntry(app, declared.get(), subject, pageKeys, opening);
        }
        for (var app : apps) {
            if (!hasPanelUseRegistration(app) || !canonical.equals(app.getJSONObject("entry").getString("path"))) continue;
            var allowed = admittedEntries(app, subject, pageKeys);
            if (allowed.isEmpty()) throw denied();
            var home = publicEntry(app, allowed).getString("entryKey");
            var use = allowed.stream().filter(entry -> entry.id().equals(home)).findFirst().orElseThrow();
            return entryResolution(app, use, allowed, pageKeys, opening);
        }
        throw entryNotFound();
    }

    private static String pathWithoutQuery(String path) {
        int query = path.indexOf('?');
        var address = query < 0 ? path : path.substring(0, query);
        return address.length() > 1 && address.endsWith("/") ? address.substring(0, address.length() - 1) : address;
    }

    public JSONObject resolveEntry(String applicationId, String useId, User user) {
        return resolveEntryById(applicationId, useId, new ApplicationSubject(user), false);
    }

    private JSONObject resolveEntryById(String applicationId, String useId, ApplicationSubject subject, boolean opening) {
        var apps = opening ? applicationsInDomain(subject.actor.domainId()) : all();
        var app = require(apps, applicationId);
        if (!inDomainId(app, subject.actor.domainId())) throw denied();
        var pageKeys = new BuiltinPageKeys(apps);
        var use = actualEntries(app, pageKeys).stream().filter(entry -> useId.equals(entry.id()))
            .findFirst().orElseThrow(ApplicationCatalog::entryNotFound);
        return resolveDeclaredEntry(app, use, subject, pageKeys, opening);
    }

    /** Registration facts for the authenticated workbench. The object owner separately checks use. */
    public JSONObject registeredEntry(String applicationId, String useId, User user) {
        var entry = panelReadRegistrations(user.getDomainId()).apply(applicationId, useId);
        return JSONObject.of("applicationId", entry.applicationId(), "use", entry.use(), "framePanelId", entry.framePanelId());
    }

    public record PanelReadRegistration(String applicationId, ApplicationPanelUse use, String framePanelId,
                                        Boolean includePlatformAgentsInChat) {
        public PanelReadRegistration(String applicationId, ApplicationPanelUse use, String framePanelId) {
            this(applicationId, use, framePanelId, null);
        }
    }

    /** A request-local view of registrations, without admitting any entry or definition. */
    public BiFunction<String, String, PanelReadRegistration> panelReadRegistrations(String domainId) {
        var apps = applicationsInDomain(domainId);
        var pageKeys = new BuiltinPageKeys(apps);
        return (applicationId, useId) -> {
            var app = apps.stream().filter(item -> applicationId.equals(item.getString("id"))).findFirst()
                .orElseThrow(ApplicationCatalog::entryNotFound);
            var use = declaredPanelEntry(app, useId, pageKeys);
            return new PanelReadRegistration(applicationId, use, entryFramePanelId(app), includePlatformAgentsInChat(app));
        };
    }

    private static ApplicationPanelUse declaredPanelEntry(JSONObject app, String useId, BuiltinPageKeys pageKeys) {
        if (!hasAssignedPanelPaths(app)) throw entryNotFound();
        return pageKeys.activeUses(app).stream().filter(use -> !use.nativeEntry() && useId.equals(use.id()))
            .findFirst().orElseThrow(ApplicationCatalog::entryNotFound);
    }

    private JSONObject resolveDeclaredEntry(JSONObject app, ApplicationPanelUse use, ApplicationSubject subject,
                                             BuiltinPageKeys pageKeys, boolean opening) {
        if (subject.actor.domainId() == null) throw denied();
        subject.preloadPanels(List.of(app), pageKeys);
        var decision = openEntryDecision(app, use, subject);
        if (!decision.allowed()) {
            if (decision.unavailable()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, decision.reason());
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, decision.code(), decision.reason(), decision.params());
        }
        return entryResolution(app, use, admittedEntries(app, subject, pageKeys), pageKeys, opening);
    }

    private static boolean singleEntry(JSONObject app, BuiltinPageKeys pageKeys) {
        return pageKeys.activeUses(app).stream().filter(ApplicationPanelUse::appearsInMenu).count() <= 1;
    }

    private static JSONObject entryResolution(JSONObject app, ApplicationPanelUse use, List<ApplicationPanelUse> allowed,
                                             BuiltinPageKeys pageKeys, boolean opening) {
        var menuUses = allowed.stream().filter(ApplicationPanelUse::appearsInMenu).toList();
        var groupKeys = new HashSet<>(menuUses.stream().map(ApplicationPanelUse::groupKey).toList());
        var groups = app.getList("groups", Group.class).stream().filter(group -> groupKeys.contains(group.key()))
            .sorted(Comparator.comparingInt(Group::sort)).toList();
        var appNames = app.getObject("names", new TypeReference<Map<String, String>>() {});
        var result = JSONObject.of("applicationId", app.getString("id"), "use", use, "framePanelId", entryFramePanelId(app),
            "menu", new EntryMenu(appNames, groups, menuUses, singleEntry(app, pageKeys)));
        if (opening) {
            result.put("allowStandalone", allowsStandalone(app));
            result.put("allowSharing", allowsSharing(app));
        }
        var settings = app.getJSONObject("panelSettings");
        if (panelManaged(app) && settings != null && settings.containsKey("theme"))
            result.put("theme", settings.getJSONObject("theme"));
        return result;
    }

    static String entryFramePanelId(JSONObject app) {
        var settings = app.getJSONObject("panelSettings");
        return entryFramePanelId(panelManaged(app), settings == null ? null : settings.getString("framePanelId"));
    }

    private static String entryFramePanelId(boolean panelManaged, String framePanelId) {
        if (framePanelId != null && (panelManaged || BuiltinProductIds.isValid(framePanelId))) return framePanelId;
        return DEFAULT_FRAME_PANEL_ID;
    }

    private static ResponseStatusException entryNotFound() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "Panel entry not found");
    }

    public JSONObject panelUses(String id, User user) {
        var apps = all();
        var app = require(apps, id);
        if (!inDomain(app, user)) throw denied();
        if (!hasPanelUseRegistration(app)) throw bad("Application has no panel use registration");
        if (!hasAssignedPanelPaths(app))
            throw new ResponseStatusException(HttpStatus.CONFLICT,
                "Panel application " + id + " must be re-registered with complete canonical paths");
        var subject = new ApplicationSubject(user);
        var pageKeys = new BuiltinPageKeys(apps);
        var admitted = admittedEntries(app, subject, pageKeys);
        if (admitted.isEmpty()) throw denied();
        return JSONObject.of("applicationId", id, "entry", publicEntry(app, admitted), "panelUses", admitted);
    }
    public JSONObject managePanelUses(String id, User user) {
        var app = require(id);
        requireDomainMaintainer(app, user);
        if (!hasPanelUseRegistration(app)) throw bad("Application has no panel use registration");
        var declaration = JSONObject.of("names", app.getJSONObject("names"), "descriptions", app.getJSONObject("descriptions"),
            "icon", app.getString("icon"), "groups", app.getList("groups", Group.class));
        if (includePlatformAgentsInChat(app) != null)
            declaration.put("includePlatformAgentsInChat", includePlatformAgentsInChat(app));
        var result = JSONObject.of("applicationId", id, "entry", app.getJSONObject("entry"),
            "panelUses", app.getList("panelUses", ApplicationPanelUse.class), "declaration", declaration,
            "allowStandalone", allowsStandalone(app), "allowSharing", allowsSharing(app), "category", app.getString("category"));
        result.putAll(app.getJSONObject("panelSettings"));
        return result;
    }

    private static void validatePanelSettings(PanelSettings settings) {
        if (settings.framePanelId() != null && settings.framePanelId().isBlank())
            throw bad("framePanelId must be nonblank");
        var delivery = settings.delivery();
        if (delivery != null && (delivery.panels() == null || delivery.projections() == null || delivery.packages() == null
            || delivery.agents() == null || delivery.skills() == null))
            throw bad("Delivery requires panels, projections, packages, agents and skills");
    }

    /**
     * Resolve a candidate panel-application declaration by the same catalogue rules as a published panels application.
     * The candidate itself is not admitted or persisted: every declared entry remains visible to the builder preview,
     * while menu shape, built-in page-key reservations, the default frame, and theme projection stay Java-owned.
     */
    public JSONObject candidateEntryResolution(String id, ApplicationController.PanelRegistration body, String entryId, User user) {
        validateId(id);
        if (user.getDomainId() == null || !id.startsWith("app-")) throw bad("A panel application requires an app- ID and domain");
        if (body == null || body.entry() == null || body.panelUses() == null || !"panels".equals(body.entry().renderer()))
            throw bad("A panels entry and local path are required");
        var declaration = body.declaration();
        if (declaration == null) throw bad("Candidate entry resolution requires application metadata");
        validate(declaration);
        if (body.category() != null && !validCategory(body.category()))
            throw bad("Application category must be business, build or admin");
        var settings = new PanelSettings(body.framePanelId(), body.theme(), body.delivery());
        validatePanelSettings(settings);
        var uses = ApplicationPanelUse.canonical(body.panelUses());
        var candidate = JSONObject.of("id", id, "domainId", user.getDomainId(), "kind", "product",
            "names", declaration.names(), "descriptions", declaration.descriptions(), "icon", declaration.icon(),
            "groups", declaration.groups(), "entry", JSONObject.of("path", ApplicationPanelUse.canonicalPath(body.entry().path()), "renderer", "panels"),
            "panelUses", uses, "panelSettings", settings.json(),
            "allowStandalone", body.allowStandalone() == null || body.allowStandalone(),
            "allowSharing", Boolean.TRUE.equals(body.allowSharing()));
        var pageKeys = new BuiltinPageKeys(all());
        var entries = actualEntries(candidate, pageKeys);
        var use = (entryId == null ? entries.stream().findFirst()
            : entries.stream().filter(entry -> entry.id().equals(entryId)).findFirst())
            .orElseThrow(ApplicationCatalog::entryNotFound);
        var resolution = entryResolution(candidate, use, entries, pageKeys, false);
        resolution.put("uses", entries);
        return resolution;
    }

    public JSONObject preparePanelSource(String id, ApplicationController.PanelRegistration body, User user, boolean createOnly) {
        requireRegistrationIdentity(user.getDomainId());
        return processPanelSource(id, body, user, createOnly, null, null, null, null);
    }

    JSONObject prepareMarketPanelSource(String id, ApplicationController.PanelRegistration body, User user,
            boolean createOnly, UUID writingInstallationId) {
        requireRegistrationIdentity(user.getDomainId());
        return processPanelSource(id, body, user, createOnly, null, writingInstallationId, null, null);
    }

    public SubjectContext productPublicationSubject(User user) {
        return new ApplicationSubject(user).panelContext().withJavaUserId(user.getId());
    }

    public JSONObject publishValidatedPanelSource(String id, ApplicationController.PanelRegistration body, User user, boolean createOnly,
                                           ValidatedReferences validation) {
        return publishValidatedPanelSource(id, body, user, createOnly, validation, null, null);
    }

    public JSONObject publishValidatedPanelSource(String id, ApplicationController.PanelRegistration body, User user, boolean createOnly,
                                           ValidatedReferences validation, Runnable writeOwnedProducts,
                                           MarketEntryPublication initialOpening) {
        requireRegistrationIdentity(user.getDomainId());
        if (body == null || validation == null || validation.references() == null || validation.candidates() == null)
            throw bad("Source publication requires validated panel references");
        return processPanelSource(id, body, user, createOnly, validation, null, initialOpening, writeOwnedProducts);
    }

    EntryOpeningResult openInitialEntries(SubjectContext subject, Set<String> openingIds,
                                          List<io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryContentCandidates> candidates) {
        return access.initialOpenEntries(subject, openingIds, candidates);
    }

    JSONObject publishMarketPanelSource(String id, ApplicationController.PanelRegistration body, User user,
            boolean createOnly, UUID writingInstallationId, ApplicationPanelReferences.References references,
            MarketEntryPublication opening) {
        requireRegistrationIdentity(user.getDomainId());
        return processPanelSource(id, body, user, createOnly, new ValidatedReferences(references, List.of()),
                writingInstallationId, opening, null);
    }

    @FunctionalInterface
    public interface MarketEntryPublication {
        EntryOpeningResult open(SubjectContext subject, Set<String> openingIds, List<InitialEntryRoot> roots);
    }

    private void requireRegistrationIdentity(String domain) {
        var user = identity.getCurrentUser();
        if (user == null || !user.isEnable() || !(RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attributes))
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "An authenticated registration request is required");
        if (domain == null || !domain.equals(user.getDomainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Application registration must be in the registrant's domain");
        if (attributes.getRequest().getAttribute(QueryGrantService.ATTRIBUTE) != null)
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The current credential cannot register an application");
    }

    private JSONObject processPanelSource(String id, ApplicationController.PanelRegistration body, User user,
                                    boolean createOnly, ValidatedReferences validation, UUID writingInstallationId,
                                    MarketEntryPublication marketOpening, Runnable writeOwnedProducts) {
        validateId(id);
        if (user.getDomainId() == null || !id.startsWith("app-")) throw bad("A panel application requires an app- ID and domain");
        if (body == null || body.entry() == null || body.panelUses() == null || !"panels".equals(body.entry().renderer()))
            throw bad("A panels entry and local path are required");
        var existing = all().stream().filter(app -> id.equals(app.getString("id"))).findFirst();
        if (createOnly && existing.isPresent()) throw applicationAlreadyExists(id);
        if (existing.isPresent() && existing.get().getString("domainId") == null) throw denied();
        if (existing.isPresent() && !panelManaged(existing.get())) throw bad("Use registration cannot take over an existing application");
        var root = assignedPanelRoot(id);
        var entryPath = ApplicationPanelUse.canonicalPath(body.entry().path());
        var uses = ApplicationPanelUse.canonical(body.panelUses());
        if (!ApplicationPanelUse.under(entryPath, root) || uses.stream().anyMatch(use -> !ApplicationPanelUse.under(use.path(), root)))
            throw ApplicationRefusals.entryPathOutOfSpace(root);
        var supplied = body.declaration();
        if (existing.isEmpty() && (supplied == null || body.initialOpenEntryIds() == null)) throw bad("New applications require metadata and initialOpenEntryIds");
        if (supplied != null && !supplied.panelUses().isEmpty()) throw bad("Supply panelUses only once");
        if (supplied != null) validate(supplied);
        if (body.category() != null && !validCategory(body.category()))
            throw bad("Application category must be business, build or admin");
        var settings = new PanelSettings(body.framePanelId(), body.theme(), body.delivery());
        validatePanelSettings(settings);
        var subject = new ApplicationSubject(user);
        subject.requireSave();
        existing.ifPresent(app -> subject.requireEdit(app, writingInstallationId));
        return transactions.execute(tx -> {
            lockCatalog();
            var current = all().stream().filter(app -> id.equals(app.getString("id"))).findFirst();
            if (createOnly && current.isPresent()) throw applicationAlreadyExists(id);
            if (current.isPresent() && current.get().getString("domainId") == null) throw denied();
            if (current.isPresent() && !panelManaged(current.get())) throw bad("Use registration cannot take over an existing application");
            current.ifPresent(app -> {
                subject.requireEdit(app, writingInstallationId);
                access.requireProductWrite(app, writingInstallationId);
            });
            var old = current.orElse(null);
            if (old == null && (supplied == null || body.initialOpenEntryIds() == null)) throw bad("New applications require metadata and initialOpenEntryIds");
            if (old != null && (body.draftOwnerUserId() != null || body.draftCoauthorIds() != null))
                throw bad("Draft ownership fields are only allowed on first publication");
            String firstPublishOwnerId = user.getId();
            List<String> firstPublishCoauthorIds = List.of();
            if (old == null) {
                if (body.draftOwnerUserId() != null) {
                    if (body.draftOwnerUserId().isBlank()) throw bad("draftOwnerUserId must be nonblank");
                    firstPublishOwnerId = body.draftOwnerUserId().trim();
                }
                if (body.draftOwnerUserId() != null || body.draftCoauthorIds() != null) {
                    firstPublishCoauthorIds = new DomainCoauthorValidator(principals).normalizeDraft(
                            user.getDomainId(), firstPublishOwnerId,
                            body.draftCoauthorIds() == null ? List.of() : body.draftCoauthorIds());
                }
                if (!user.getId().equals(firstPublishOwnerId) && !firstPublishCoauthorIds.contains(user.getId())) {
                    throw denied();
                }
            }
            var useIds = new HashSet<>(uses.stream().map(ApplicationPanelUse::id).toList());
            if (body.initialOpenEntryIds() != null && (old == null || marketOpening != null)
                    && !useIds.containsAll(body.initialOpenEntryIds()))
                throw ApplicationRefusals.initialOpenEntriesInvalid();
            if (uses.stream().anyMatch(use -> use.groupKey() != null))
                validateUseGroups(uses, supplied == null ? old.getList("groups", Group.class) : supplied.groups());
            var entry = JSONObject.of("path", entryPath, "renderer", "panels");
            validateMappings(id, user.getDomainId(), entry, uses);
            var openingIds = old == null || marketOpening != null && body.initialOpenEntryIds() != null
                    ? entryTargets(id, body.initialOpenEntryIds()) : Set.<String>of();
            var roots = ApplicationEntryEvents.roots(id, uses, entryFramePanelId(true, settings.framePanelId()));
            var openingRoots = openingIds.stream().sorted()
                .map(key -> new InitialEntryRoot(key, roots.getOrDefault(key, ApplicationEntryEvents.Roots.EMPTY)))
                .toList();
            var changedUses = withChangedIcons(old, uses);
            var icon = supplied == null ? null : changedIcon(old, supplied.icon());
            var references = ApplicationPanelReferences.registrationReferences(user.getDomainId(), id, settings.framePanelId(),
                changedUses, settings.delivery(), settings.theme(), icon, openingRoots);
            if (validation == null) return JSONObject.of("references", references);
            if (!references.equals(validation.references()))
                throw ApplicationRefusals.registrationChanged();
            lockEntryEventStream();
            boolean allowStandalone = body.allowStandalone() != null ? body.allowStandalone() : (old == null || allowsStandalone(old));
            boolean allowSharing = body.allowSharing() != null ? body.allowSharing() : (old != null && allowsSharing(old));
            String category = body.category() != null ? body.category() : (old == null ? "business" : old.getString("category"));
            JSONObject stored;
            if (old != null && supplied == null) {
                db.update("UPDATE sys_application SET entry=?::jsonb,entry_path=?,panel_uses=?::jsonb,panel_settings=?::jsonb,allow_standalone=?,allow_sharing=?,category=?,updated_at=now() WHERE id=?",
                    entry.toJSONString(), entryPath, JSON.toJSONString(uses, JSONWriter.Feature.WriteMapNullValue),
                    settings.json().toJSONString(), allowStandalone, allowSharing, category, id);
                stored = require(id);
            } else {
                var declaration = new Declaration(supplied.names(), supplied.descriptions(), supplied.icon(), supplied.groups(),
                    supplied.includePlatformAgentsInChat(), uses);
                save(id, user.getDomainId(), "workbench", old == null ? firstPublishOwnerId : old.getString("ownerUserId"),
                    old == null ? firstPublishCoauthorIds : List.of(),
                    "product", old == null ? "apps" : old.getString("rail"), category,
                    old == null ? 100 : old.getIntValue("sort"), entry, null, null, declaration, settings.json(),
                    allowStandalone, allowSharing);
                stored = require(id);
            }
            if (writeOwnedProducts != null) {
                writeOwnedProducts.run();
            }
            if (old != null) {
                var removed = old.getList("panelUses", ApplicationPanelUse.class).stream().map(ApplicationPanelUse::id)
                    .filter(key -> !useIds.contains(key)).toList();
                if (!removed.isEmpty()) access.retireEntries(user.getDomainId(), entryTargets(id, removed));
            }
            ApplicationEntryEvents.append(db, user.getDomainId(), user.getId(),
                old == null ? Map.of() : ApplicationEntryEvents.roots(old), ApplicationEntryEvents.roots(stored));
            var openingAccess = openingIds.isEmpty() ? EntryOpeningResult.empty()
                : marketOpening != null ? marketOpening.open(subject.context(), openingIds, openingRoots)
                : access.initialOpenEntries(subject.context(), openingIds, validation.candidates());
            return JSONObject.of("applicationId", id, "entry", entry, "panelUses", uses, "openingAccess", openingAccess);
        });
    }
    private static Set<String> entryTargets(String id, Collection<String> keys) {
        return keys.stream().map(key -> ApplicationEntryEvents.entryId(id, key))
            .collect(java.util.stream.Collectors.toUnmodifiableSet());
    }

    private static ResponseStatusException applicationAlreadyExists(String id) {
        return ApplicationRefusals.alreadyExists(id);
    }

    static String assignedPanelRoot(String id) { return "/applications/" + id; }
    /** Below /applications/ only domain applications live; the bare /applications stays the built-in gallery's entry. */
    private static boolean inAssignedSpace(String path) { return path.startsWith("/applications/"); }

    private static boolean hasAssignedPanelPaths(JSONObject app) {
        if (!panelManaged(app) || app.getString("domainId") == null) return true;
        var root = assignedPanelRoot(app.getString("id"));
        return ApplicationPanelUse.under(app.getJSONObject("entry").getString("path"), root)
            && app.getList("panelUses", ApplicationPanelUse.class).stream().allMatch(use -> ApplicationPanelUse.under(use.path(), root));
    }

    private static final String CATALOG_LOCK = "application-catalog";

    void lockCatalog() {
        db.queryForObject("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", Object.class, CATALOG_LOCK);
    }

    void lockEntryEventStream() {
        // Domain deletion takes the stream lock before writing the same domain-owned tables.
        PlatformEvents.lockStream(db);
    }

    public static ResponseStatusException bad(String reason) { return new ResponseStatusException(HttpStatus.BAD_REQUEST, reason); }
    public static ResponseStatusException denied() { return ApplicationRefusals.forbidden(); }
}
