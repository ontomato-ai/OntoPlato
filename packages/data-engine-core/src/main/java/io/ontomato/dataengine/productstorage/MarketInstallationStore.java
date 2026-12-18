package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import org.springframework.context.i18n.LocaleContextHolder;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.springframework.context.annotation.DependsOn;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@DependsOn("governedProductStorageSchema")
public class MarketInstallationStore {
    private final JdbcTemplate db;
    private final ObjectMapper json;

    MarketInstallationStore(JdbcTemplate db, ObjectMapper json) {
        this.db = db;
        this.json = json;
    }

    public record Product(String kind, String id, String version, String ownership,
            @JsonInclude(JsonInclude.Include.NON_NULL) String sourceId) {}
    public record Grant(String policyId, String targetKind, String targetId, String verb) {}
    public record PackageFacts(UUID instanceId, String id, String title, String version, String platformRange,
                               String checksum, String sourceLevel, String acquisition, Map<String, JsonNode> inputs) {}
    public record Facts(String id, @JsonInclude(JsonInclude.Include.NON_NULL) String title,
                        String version, String platformRange, String checksum, String sourceLevel,
                        String acquisition, Map<String, JsonNode> inputs, List<Product> products, List<Grant> grants) {}
    public record Installation(UUID instanceId, String domainId, Facts facts) {}
    public record ExecutionEngineAgentUsage(String domainId, String domainName, String agentId, String agentName) {}

    private static final String COLUMNS = "instance_id, domain_id, facts";
    private static final String SCOPE = "domain_id IS NOT DISTINCT FROM ?";
    private static final Set<String> TRANSACTIONAL_PRODUCT_KINDS = Set.of(
            "APPLICATION", "ENTRY", "PANEL", "PROJECTION",
            "COMPONENT_PACKAGE", "PLATFORM_COMPONENT_PACKAGE", "DOMAIN_COMPONENT_PACKAGE",
            "COMPONENT", "SKILL",
            "IDENTITY_PLUGIN", "DATA_ADAPTER", "DATA_ADAPTER_TYPE");

    @Transactional
    public Installation createFromWorkbench(Installation installation) {
        requireIndependentRecord(installation);
        return create(installation);
    }

    @Transactional
    public Installation updateFromWorkbench(Installation installation) {
        requireIndependentRecord(installation);
        requireIndependentRecord(get(installation.domainId(), installation.instanceId(), true));
        return update(installation);
    }

    @Transactional
    public void deleteFromWorkbench(String domainId, UUID instanceId) {
        requireIndependentRecord(get(domainId, instanceId, true));
        delete(domainId, instanceId);
    }

    private static void requireIndependentRecord(Installation installation) {
        if (installation.facts().products().stream().anyMatch(product -> TRANSACTIONAL_PRODUCT_KINDS.contains(product.kind().toUpperCase(Locale.ROOT)))) {
            throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_OWNER_TRANSACTION_REQUIRED",
                    "This installation record must be changed in the product owner's transaction.");
        }
    }

    @Transactional
    public Installation create(Installation installation) {
        try {
            db.update("INSERT INTO market_installation (instance_id, domain_id, facts) VALUES (?, ?, ?::jsonb)",
                    installation.instanceId(), installation.domainId(), json.valueToTree(installation.facts()).toString());
        } catch (DuplicateKeyException conflict) {
            var refusal = new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_INSTANCE_EXISTS",
                    "Installation instance already exists");
            refusal.initCause(conflict);
            throw refusal;
        }
        return installation;
    }

    @Transactional
    public Installation update(Installation installation) {
        var changed = db.update("UPDATE market_installation SET facts = ?::jsonb WHERE instance_id = ? AND "
                + SCOPE + " AND facts->>'id' = ?", json.valueToTree(installation.facts()).toString(),
                installation.instanceId(), installation.domainId(), installation.facts().id());
        requireMatch(changed);
        return installation;
    }

    @Transactional
    public void delete(String domainId, UUID instanceId) {
        requireMatch(db.update("DELETE FROM market_installation WHERE instance_id = ? AND " + SCOPE, instanceId, domainId));
    }

    public Installation get(String domainId, UUID instanceId) {
        return get(domainId, instanceId, false);
    }

    private Installation get(String domainId, UUID instanceId, boolean lockRow) {
        var matches = db.query("SELECT " + COLUMNS + " FROM market_installation WHERE instance_id = ? AND " + SCOPE
                + (lockRow ? " FOR UPDATE" : ""), this::read, instanceId, domainId);
        requireMatch(matches.size());
        return matches.getFirst();
    }

    public List<Installation> list(String domainId) {
        return db.query("SELECT " + COLUMNS + " FROM market_installation WHERE " + SCOPE
                + " ORDER BY facts->>'id', instance_id", this::read, domainId);
    }

    /** Lists deployment-level and all domain-level installations for domainless super-admin upgrade preflight. */
    public List<Installation> listAll() {
        return db.query("SELECT " + COLUMNS + " FROM market_installation"
                + " ORDER BY domain_id NULLS FIRST, facts->>'id', instance_id", this::read);
    }

    /** Lists all agents across all domains whose definition explicitly selects the given execution engine. */
    public List<ExecutionEngineAgentUsage> findAgentsUsingExecutionEngine(String engineId) {
        return db.query("""
                SELECT o.domain_id,
                       COALESCE(NULLIF(BTRIM(d.name), ''), o.domain_id) AS domain_name,
                       o.id AS agent_id,
                       COALESCE(NULLIF(BTRIM(o.name), ''), NULLIF(BTRIM(o.definition->>'name'), ''), o.id) AS agent_name
                FROM governed_product_object o
                LEFT JOIN sys_domain d ON d.id = o.domain_id
                WHERE o.kind = 'AGENT' AND o.definition->>'engine' = ?
                ORDER BY domain_name, o.domain_id, agent_name, o.id
                """,
                (row, index) -> new ExecutionEngineAgentUsage(
                        row.getString("domain_id"),
                        row.getString("domain_name"),
                        row.getString("agent_id"),
                        row.getString("agent_name")),
                engineId);
    }

    /** Finds installations that introduced the product, for the owner's lifecycle operations. */
    public List<Installation> findByProduct(String domainId, String kind, String id) {
        return db.query("SELECT " + COLUMNS + " FROM market_installation WHERE " + SCOPE
                + " AND facts->'products' @> jsonb_build_array(jsonb_build_object("
                + "'kind', ?::text, 'id', ?::text, 'ownership', 'installed'))",
                this::read, domainId, kind, id);
    }

    /** Finds installations in the scope matching the market package identifier. */
    public List<Installation> findByMarketId(String domainId, String marketId) {
        return db.query("SELECT " + COLUMNS + " FROM market_installation WHERE " + SCOPE
                + " AND facts->>'id' = ? ORDER BY instance_id",
                this::read, domainId, marketId);
    }

    /** Removes any installation records that introduced the given product when removed or replaced outside the market. */
    @Transactional
    public int deleteByProduct(String domainId, String kind, String id) {
        return db.update("DELETE FROM market_installation WHERE " + SCOPE
                + " AND facts->'products' @> jsonb_build_array(jsonb_build_object("
                + "'kind', ?::text, 'id', ?::text, 'ownership', 'installed'))",
                domainId, kind, id);
    }

    public boolean isManagedProduct(String domainId, String kind, String id) {
        return blocksProductWrite(domainId, kind, id, null);
    }

    public static String managedMessage(Locale locale) {
        return GovernancePanelCopy.of(locale != null ? locale.toLanguageTag() : "en").get("market.installation.managed");
    }

    /** A market writer can change its own products only. Ordinary writes have no installation identity. */
    public void requireProductWrite(String domainId, String kind, String id, UUID writingInstallationId) {
        if (blocksProductWrite(domainId, kind, id, writingInstallationId)) {
            throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_INSTALLATION_MANAGED",
                    managedMessage(LocaleContextHolder.getLocale()));
        }
    }

    private boolean blocksProductWrite(String domainId, String kind, String id, UUID writingInstallationId) {
        return findByProduct(domainId, kind, id).stream()
                .anyMatch(installation -> !installation.instanceId().equals(writingInstallationId));
    }

    public static boolean declaresUnmappedInputs(JsonNode definition) {
        if (definition.has("marketInputNames")) return true;
        for (var binding : definition.path("operations")) {
            if (binding.has("unmappedInput")) return true;
        }
        return false;
    }

    /** Ordinary writers may keep an installed binding verbatim, but may not author market input state. */
    public void requireInputDeclarationWrite(JsonNode definition, JsonNode previous, boolean writingMarketPackage) {
        if (writingMarketPackage) return;
        for (var item : definition.path("operations").properties()) {
            if (item.getValue().has("unmappedInput") && (previous == null
                    || !item.getValue().equals(previous.path("operations").path(item.getKey())))) {
                throw inputDeclarationWriteForbidden();
            }
        }
        if (definition.has("marketInputNames") && (previous == null
                || !Objects.equals(definition.get("marketInputNames"), previous.get("marketInputNames")))) {
            throw inputDeclarationWriteForbidden();
        }
    }

    private static PlatformRefusalException inputDeclarationWriteForbidden() {
        return new PlatformRefusalException(HttpStatus.FORBIDDEN, "MARKET_INPUT_OWNER_REQUIRED",
                "Only the application market installer can write an unmapped input binding.");
    }

    private Installation read(ResultSet row, int index) throws SQLException {
        try {
            return new Installation(row.getObject("instance_id", UUID.class), row.getString("domain_id"),
                    json.readValue(row.getString("facts"), Facts.class));
        } catch (JsonProcessingException invalid) {
            throw new IllegalStateException("Invalid persisted market installation facts", invalid);
        }
    }

    private static void requireMatch(int affectedRows) {
        if (affectedRows == 0) throw new PlatformRefusalException(
                HttpStatus.NOT_FOUND, "MARKET_INSTANCE_NOT_FOUND", "Installation instance not found");
    }
}
