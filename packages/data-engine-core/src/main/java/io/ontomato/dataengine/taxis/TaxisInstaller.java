package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.multisource.ClassRoute;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DataSourceRouter;
import io.ontomato.dataengine.dataAdapter.MultiDataSourceValidator;
import io.ontomato.dataengine.episteme.EpistemeSchema;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@Owned
@ConditionalOnProperty(name = "taxis.domains")
public class TaxisInstaller {
    private static final String SOURCE = "taxis";
    // The localized permission dictionary is static. Only configured domains have a live installer.
    @Component
    static class Operations implements ManagementOperations.Contributor {
        @Override public List<ManagementOperations.Operation> managementOperations() {
            return List.of(new ManagementOperations.Operation("taxis.install", "Install Taxis",
                    ManagementOperations.Access.CHANGE),
                    new ManagementOperations.Operation("taxis.executors", "Manage execution adapters",
                            ManagementOperations.Access.CHANGE));
        }
    }

    private final SaTokenIdentityService identity;
    private final AuthorizationSubjects subjects;
    private final TaxisBridge bridge;
    private final TaxisCatalogue registry;
    private final BusinessConfigService settings;
    private final AdminService ontology;
    private final DataAdapterRegistry adapters;
    private final JdbcTemplate jdbc;

    public TaxisInstaller(SaTokenIdentityService identity, AuthorizationSubjects subjects, TaxisBridge bridge,
            ActionDao actions, FunctionDao functions, MetricViewDao metrics, BusinessConfigService settings,
            AdminService ontology, DataAdapterRegistry adapters, JdbcTemplate jdbc) {
        this.identity = identity;
        this.subjects = subjects;
        this.bridge = bridge;
        this.registry = new TaxisCatalogue(bridge, actions, functions, metrics);
        this.settings = settings;
        this.ontology = ontology;
        this.adapters = adapters;
        this.jdbc = jdbc;
    }

    @PostMapping("/taxis/install")
    @ManagementEndpoint("taxis.install")
    @Transactional(rollbackFor = Exception.class, isolation = Isolation.SERIALIZABLE)
    public Map<String, Object> install(HttpServletRequest request) throws Exception {
        identity.requireQueryAccess();
        var user = identity.getCurrentUser();
        String domain = user.getDomainId();
        if (PreviewExecution.isPreview(request) || !subjects.resolveRoles(domain, user.getId()).administrator())
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "Installation requires a live domain administrator");
        var site = bridge.site(domain);
        var catalogue = bridge.catalogue(site);
        jdbc.queryForList("SELECT pg_advisory_xact_lock(hashtext(?))", "taxis:install:" + domain);
        var config = settings.get(domain);
        // Preserve the internal rule, including unrelated annotations not present in the pretty export.
        var rule = JSON.parseObject(JSON.toJSONString(ontology.getJSONRule(domain)));
        var views = merge(config, rule, catalogue, site);
        MultiDataSourceValidator.validate(config.getMultiDataSource(), adapters);
        if (!adapters.create(config, rule).validateOntoMap(rule).isEmpty())
            throw new IllegalStateException("Invalid Taxis source routing");
        settings.set(config, domain);
        ontology.writeJSONRule(rule, domain);
        @SuppressWarnings("unchecked")
        var classes = (List<Map<String, Object>>) rule.get("classDef");
        return Map.of("domainId", domain, "version", 1, "classes", views,
                "actions", registry.registerActions(domain, user.getId(), views),
                "metrics", registry.registerMetrics(domain, user.getId(), views, classes));
    }

    static boolean installed(BusinessConfig config, TaxisBridge.Site site) {
        var multi = config.getMultiDataSource();
        if (!"multi".equals(config.getDataAdapter()) || multi == null) return false;
        var source = multi.source(SOURCE);
        if (source == null || !source.isReadOnly() || !"postgresql".equals(source.getAdapterType())) return false;
        var connection = source.getConnection();
        return SOURCE.equals(new DataSourceRouter(multi).sourceOfClass(TaxisBridge.PROJECT))
                && (site.readerUrl() + "?currentSchema=taxis_" + site.domain()).equals(connection.get("url"))
                && ("taxis_" + site.domain() + "_reader").equals(connection.get("user"));
    }

    private static ClassRoute route(String name, String source) {
        var route = new ClassRoute();
        route.setSourceId(source);
        route.setForOntoMap(name);
        return route;
    }

    private static MultiDataSourceDefinition sources(BusinessConfig config, List<String> existing) {
        if ("multi".equals(config.getDataAdapter())) return Objects.requireNonNull(config.getMultiDataSource());
        var result = new MultiDataSourceDefinition();
        if (config.getMultiDataSource() != null)
            throw new IllegalStateException("Resolve inactive multi-source settings before installing Taxis");
        if (config.getDataAdapter() != null && !config.getDataAdapter().isBlank()) {
            var source = new DataSourceEntry();
            source.setId("primary");
            source.setLabel("Primary");
            source.setAdapterType(config.getDataAdapter());
            source.setConnection(config.getDataAdapterConnections().getOrDefault(config.getDataAdapter(), new DataAdapterConnection()));
            result.getDataSources().add(source);
            for (var name : existing)
                if (!EpistemeSchema.isManagedClass(config.getEpisteme(), name))
                    result.getClasses().add(route(name, "primary"));
        }
        return result;
    }

    // Labels and visibility can be customized, but a changed key or column type would
    // otherwise rebind existing grants to a different object contract.
    private static void checkAttributes(JSONArray existing, JSONArray expected) {
        if (existing == null || existing.size() != expected.size())
            throw new IllegalStateException("Changed Taxis columns");
        for (int index = 0; index < expected.size(); index++) {
            var actual = existing.getJSONObject(index);
            var column = expected.getJSONObject(index);
            if (!Objects.equals(actual.getString("name"), column.getString("name"))
                    || !Objects.equals(actual.getString("type"), column.getString("type"))
                    || actual.getBooleanValue("primaryKey") != column.getBooleanValue("primaryKey"))
                throw new IllegalStateException("Changed Taxis column contract");
        }
    }

    static List<String> merge(BusinessConfig config, JSONObject rule, JSONObject catalogue, TaxisBridge.Site site) {
        var classes = rule.getJSONArray("classDef");
        var names = new ArrayList<String>();
        for (int i = 0; i < classes.size(); i++) names.add(classes.getJSONObject(i).getString("className"));
        var multi = sources(config, names);
        var router = new DataSourceRouter(multi);
        var source = multi.source(SOURCE);
        var connection = new DataAdapterConnection();
        connection.put("url", site.readerUrl() + "?currentSchema=taxis_" + site.domain());
        connection.put("user", "taxis_" + site.domain() + "_reader");
        connection.put("password", site.readerPassword());
        if (source == null) {
            source = new DataSourceEntry();
            source.setId(SOURCE);
            source.setLabel("Taxis");
            source.setAdapterType("postgresql");
            source.setReadOnly(true);
            multi.getDataSources().add(source);
        } else if (!source.isReadOnly() || !"postgresql".equals(source.getAdapterType())
                || !connection.get("url").equals(source.getConnection().get("url"))
                || !connection.get("user").equals(source.getConnection().get("user"))) {
            throw new IllegalStateException("Occupied Taxis data source");
        }
        source.setConnection(connection);
        var views = new ArrayList<String>();
        var definitions = catalogue.getJSONArray("classDefs");
        for (int i = 0; i < definitions.size(); i++) {
            var item = definitions.getJSONObject(i);
            var name = item.getString("name");
            if (!name.matches("taxis_[a-z_]+_v1") || views.contains(name))
                throw new IllegalArgumentException("Invalid Taxis view");
            views.add(name);
            if (names.contains(name)) {
                if (!SOURCE.equals(router.sourceOfClass(name)))
                    throw new IllegalStateException("Occupied Taxis class " + name);
                checkAttributes(classes.getJSONObject(names.indexOf(name)).getJSONArray("attrs"), item.getJSONArray("attrs"));
                continue;
            }
            if (router.sourceOfClass(name) != null) throw new IllegalStateException("Occupied Taxis route");
            var attrs = item.getJSONArray("attrs");
            for (int a = 0; a < attrs.size(); a++) {
                var attr = attrs.getJSONObject(a);
                if (!attr.getString("name").matches("[a-z_]+")) throw new IllegalStateException("Invalid Taxis attribute");
                attr.put("showName", attr.getString("name").replace('_', ' '));
                attr.put("bizzkey", "title".equals(attr.getString("name")));
            }
            classes.add(JSONObject.of("className", name, "showName", "Taxis " + item.getString("showName"),
                    "classDesc", "Taxis " + name, "attrs", attrs));
            names.add(name);
            multi.getClasses().add(route(name, SOURCE));
        }
        if (!views.contains(TaxisBridge.PROJECT)) throw new IllegalArgumentException("Missing project view");
        var edges = catalogue.getJSONObject("relationshipDefs");
        var relationships = rule.getJSONObject("relationship_rule");
        if (relationships == null) relationships = new JSONObject();
        for (var key : edges.keySet()) {
            var edge = edges.getJSONObject(key);
            if (!views.contains(edge.getString("fromClass")) || !views.contains(edge.getString("toClass"))
                    || !"fk".equals(edge.getString("type"))) throw new IllegalStateException("Invalid Taxis relationship");
            var mapped = JSONObject.of("fromclass", edge.get("fromClass"), "toclass", edge.get("toClass"),
                    "fromField", edge.get("fromField"), "toField", edge.get("toField"), "type", "fk", "desc", edge.get("desc"));
            var previous = relationships.getJSONObject(key);
            if (previous != null && !previous.entrySet().containsAll(mapped.entrySet()))
                throw new IllegalStateException("Occupied Taxis relationship");
            relationships.putIfAbsent(key, mapped);
        }
        rule.put("relationship_rule", relationships);
        rule.put("classDef", classes);
        rule.put("classlist", names);
        config.setMultiDataSource(multi);
        config.setDataAdapter("multi");
        return views;
    }
}
