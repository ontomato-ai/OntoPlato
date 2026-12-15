package io.ontomato.dataengine.productstorage;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.JsonNode;
import jakarta.annotation.PostConstruct;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;
import java.util.regex.Pattern;
import org.springframework.context.annotation.DependsOn;
import org.springframework.dao.support.DataAccessUtils;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@DependsOn("jdbcInitDb")
public class RailDefaults {
    public static final String APPLICATION = "application";
    public static final String AGENT = "agent";
    private static final List<String> FACTORY_APPLICATIONS = List.of("dashboards", "schedules", "browser", "episteme");
    private static final List<String> FACTORY_AGENTS = List.of("regular", "analysis", "knowledge-governance");
    private static final Pattern AGENT_ID = Pattern.compile("[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}");

    private final JdbcTemplate jdbc;
    private final GovernedProductStore products;
    private final PresetAgentCatalog presets;

    RailDefaults(JdbcTemplate jdbc, GovernedProductStore products, PresetAgentCatalog presets) {
        this.jdbc = jdbc;
        this.products = products;
        this.presets = presets;
    }

    @PostConstruct
    void createTable() {
        ensureTable(jdbc);
    }

    public static void ensureTable(JdbcTemplate jdbc) {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS domain_rail_default (
                    domain_id varchar(64) PRIMARY KEY REFERENCES sys_domain(id) ON DELETE CASCADE,
                    items jsonb NOT NULL CHECK (jsonb_typeof(items) = 'array')
                )
                """);
    }

    public record Item(String kind, String id) {
        public Item {
            if ((!APPLICATION.equals(kind) && !AGENT.equals(kind)) || id == null || id.isEmpty()
                    || (AGENT.equals(kind) && !AGENT_ID.matcher(id).matches()))
                throw new IllegalArgumentException("Invalid rail default reference");
        }
    }

    public static List<Item> parseItems(JsonNode value) {
        if (!value.isArray()) throw new IllegalArgumentException("Expected a rail default items array");
        var items = new ArrayList<Item>();
        var seen = new HashSet<Item>();
        for (var node : value) {
            if (!node.isObject() || node.size() != 2) throw new IllegalArgumentException("Invalid rail default reference");
            var item = new Item(node.path("kind").textValue(), node.path("id").textValue());
            if (!seen.add(item)) throw new IllegalArgumentException("Duplicate rail default reference");
            items.add(item);
        }
        return List.copyOf(items);
    }

    public Map<String, String> presetKinds(String domain) {
        var kinds = new LinkedHashMap<String, String>();
        products.presetAgents(domain, presetKinds()).forEach(row -> kinds.put(row.id(), row.definition().get("kind").textValue()));
        return kinds;
    }

    public Map<String, String> presetIds(String domain) {
        return presetIds(domain, presetKinds());
    }

    private List<String> presetKinds() {
        return presets.presets().stream().map(PresetAgentCatalog.Preset::kind).toList();
    }

    private Map<String, String> presetIds(String domain, List<String> kinds) {
        var ids = new LinkedHashMap<String, String>();
        products.presetAgents(domain, kinds).stream().sorted(Comparator.comparing(ProductStorageTypes.StoredRecord::id))
                .forEach(row -> ids.putIfAbsent(row.definition().get("kind").textValue(), row.id()));
        return ids;
    }

    public List<Item> effective(String domain) {
        String configured = DataAccessUtils.singleResult(jdbc.queryForList(
                "SELECT items::text FROM domain_rail_default WHERE domain_id = ?", String.class, domain));
        if (configured != null) {
            return JSON.parseArray(configured, Item.class);
        }
        var items = new ArrayList<Item>();
        FACTORY_APPLICATIONS.forEach(id -> items.add(new Item(APPLICATION, id)));
        var agents = presetIds(domain, FACTORY_AGENTS);
        for (String kind : FACTORY_AGENTS) {
            if (agents.containsKey(kind)) items.add(new Item(AGENT, agents.get(kind)));
        }
        return List.copyOf(items);
    }

    public void save(String domain, List<Item> items) {
        jdbc.update("""
                INSERT INTO domain_rail_default (domain_id, items) VALUES (?, ?::jsonb)
                ON CONFLICT (domain_id) DO UPDATE SET items = excluded.items
                """, domain, JSON.toJSONString(items));
    }

    @Transactional
    public void change(String domain, Consumer<List<Item>> edit) {
        jdbc.queryForObject("SELECT id FROM sys_domain WHERE id = ? FOR NO KEY UPDATE", String.class, domain);
        var items = new ArrayList<>(effective(domain));
        edit.accept(items);
        save(domain, items);
    }

    public List<ProductStorageTypes.StoredRecord> agents(String domain, List<String> ids) {
        return products.byIds(domain, ProductStorageTypes.Kind.AGENT, ids, true, false);
    }

    public static boolean enabledPlatformAgent(ProductStorageTypes.StoredRecord record) {
        return "agents".equals(record.definition().path("applicationId").textValue())
                && record.definition().path("enabled").booleanValue();
    }

    public static int neighbor(List<Item> items, int index, int step) {
        for (int neighbor = index + step; neighbor >= 0 && neighbor < items.size(); neighbor += step) {
            if (items.get(neighbor).kind().equals(items.get(index).kind())) return neighbor;
        }
        return -1;
    }
}
