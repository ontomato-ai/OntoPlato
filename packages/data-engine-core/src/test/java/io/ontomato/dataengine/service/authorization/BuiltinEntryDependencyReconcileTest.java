package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.applications.ApplicationEntryEvents.Roots;
import io.ontomato.dataengine.productstorage.BuiltinProductCatalog;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies.Dependency;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies.Entry;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.sql.ResultSet;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class BuiltinEntryDependencyReconcileTest {
    private static final String DOMAIN = "dom-1";
    private static final String POLICY = "pol-1";
    private static final String OTHER_POLICY = "pol-2";
    private static final String ENTRY_KEY = "agents/agents-agent-settings";
    private static final Roots EMPTY_ROOTS = new Roots(List.of(), List.of(), null);

    @Test
    void backfillsOnlyNewlyAddedBuiltinDependenciesAndRespectsManualRevocations() {
        var baselineRows = new ArrayList<Object[]>();
        var entryGrants = List.of(
                new String[] { DOMAIN, POLICY, ENTRY_KEY },
                new String[] { DOMAIN, OTHER_POLICY, "browser/browser-data" });
        var storedGrants = new LinkedHashSet<ObjectGrant>();
        storedGrants.add(new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PANEL, "builtin-product-agent-detail"), Verb.USE, null));
        storedGrants.add(new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PROJECTION, "builtin-product-old-proj"), Verb.USE, null));
        storedGrants.add(new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PROJECTION, "builtin-product-retired-proj"), Verb.USE, null));

        var currentBuiltinEntries = new AtomicReference<List<Entry>>(List.of());
        var currentDomainEntries = new AtomicReference<Map<String, List<Entry>>>(Map.of());

        var jdbc = mockJdbc(baselineRows, entryGrants);
        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        var transactions = new TransactionTemplate(txManager);

        var store = mock(JdbcAuthorizationStore.class);
        when(store.objectGrantsForVerbs(any(), any(), any())).thenAnswer(inv -> {
            ObjectTarget target = inv.getArgument(0);
            Set<Verb> verbs = inv.getArgument(1);
            Set<String> policyIds = inv.getArgument(2);
            return storedGrants.stream()
                    .filter(g -> policyIds.contains(g.policyId()) && g.target().equals(target) && verbs.contains(g.verb()))
                    .toList();
        });
        doAnswer(inv -> {
            storedGrants.add(inv.getArgument(0));
            return null;
        }).when(store).grantObject(any());

        var deps = mock(GovernedEntryDependencies.class);
        when(deps.readBuiltinEntries()).thenAnswer(inv -> currentBuiltinEntries.get());
        when(deps.readRegistered(anyString(), any())).thenAnswer(inv -> {
            String domainId = inv.getArgument(0);
            Set<String> keys = inv.getArgument(1);
            return currentDomainEntries.get().getOrDefault(domainId, List.of()).stream()
                    .filter(e -> keys.contains(e.entryKey()))
                    .toList();
        });

        var policies = new ApplicationEntryPolicies(null, store, null, null, deps, null, jdbc, transactions);

        // 1. First boot on an already-upgraded domain (baseline empty): R58 added builtin-product-chat-proj.
        var v1Builtin = List.of(
                new Dependency("PANEL", "builtin-product-agent-detail", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-old-proj", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-retired-proj", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-chat-proj", "USE", null, false));
        currentBuiltinEntries.set(List.of(new Entry(ENTRY_KEY, EMPTY_ROOTS, v1Builtin)));
        currentDomainEntries.set(Map.of(DOMAIN, List.of(new Entry(ENTRY_KEY, EMPTY_ROOTS, v1Builtin))));

        assertTrue(policies.reconcileBuiltinEntryDependencies().isEmpty());
        assertTrue(storedGrants.contains(new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PROJECTION, "builtin-product-chat-proj"), Verb.USE, null)));
        assertFalse(storedGrants.stream().anyMatch(g -> g.policyId().equals(OTHER_POLICY)));
        assertEquals(4, baselineRows.size());

        // 2. Admin manually revokes builtin-product-old-proj; same-version restart MUST NOT re-add it.
        var revoked = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PROJECTION, "builtin-product-old-proj"), Verb.USE, null);
        assertTrue(storedGrants.remove(revoked));
        assertTrue(policies.reconcileBuiltinEntryDependencies().isEmpty());
        assertFalse(storedGrants.contains(revoked));

        // 3. Future upgrade adds builtin-product-v2-proj + preset:assistant, retires builtin-product-retired-proj.
        var v2Builtin = List.of(
                new Dependency("PANEL", "builtin-product-agent-detail", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-old-proj", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-chat-proj", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-v2-proj", "USE", null, false),
                new Dependency("AGENT", "preset:assistant", "USE", "assistant", false));
        var v2Domain = List.of(
                new Dependency("PANEL", "builtin-product-agent-detail", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-old-proj", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-chat-proj", "USE", null, false),
                new Dependency("PROJECTION", "builtin-product-v2-proj", "USE", null, false),
                new Dependency("AGENT", "domain-preset-uuid", "USE", "assistant", false));
        currentBuiltinEntries.set(List.of(new Entry(ENTRY_KEY, EMPTY_ROOTS, v2Builtin)));
        currentDomainEntries.set(Map.of(DOMAIN, List.of(new Entry(ENTRY_KEY, EMPTY_ROOTS, v2Domain))));

        assertTrue(policies.reconcileBuiltinEntryDependencies().isEmpty());
        // Newly added projection and resolved preset agent are backfilled:
        assertTrue(storedGrants.contains(new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PROJECTION, "builtin-product-v2-proj"), Verb.USE, null)));
        assertTrue(storedGrants.contains(new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.AGENT, "domain-preset-uuid"), Verb.USE, null)));
        // Admin-revoked dependency is NOT restored:
        assertFalse(storedGrants.contains(revoked));
        // Retired dependency is NOT deleted:
        assertTrue(storedGrants.contains(new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PROJECTION, "builtin-product-retired-proj"), Verb.USE, null)));
        // Baseline updated to v2 (5 items, with canonical preset:assistant key):
        assertEquals(5, baselineRows.size());
        assertTrue(baselineRows.stream().anyMatch(r -> "AGENT".equals(r[1]) && "preset:assistant".equals(r[2])));
    }

    @Test
    void reconcilesOfficialSdkComponentBaselineIntoDomainMemberDefaultWithoutRestoringManualRevocations() {
        var baselineRows = new ArrayList<Object[]>();
        var storedGrants = new LinkedHashSet<ObjectGrant>();
        var jdbc = mockJdbc(baselineRows, List.of());
        when(jdbc.queryForList("SELECT id FROM sys_domain ORDER BY id FOR KEY SHARE", String.class))
                .thenReturn(List.of(DOMAIN));

        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        var transactions = new TransactionTemplate(txManager);

        var members = mock(DomainMemberPolicy.class);
        when(members.require(DOMAIN)).thenReturn(new PolicyRef("member-role", "member-policy", PolicyKind.OBJECT));

        var store = mock(JdbcAuthorizationStore.class);
        when(store.objectGrantsForVerbs(any(), any(), any())).thenAnswer(inv -> {
            ObjectTarget target = inv.getArgument(0);
            Set<Verb> verbs = inv.getArgument(1);
            Set<String> policyIds = inv.getArgument(2);
            return storedGrants.stream()
                    .filter(g -> policyIds.contains(g.policyId()) && g.target().equals(target) && verbs.contains(g.verb()))
                    .toList();
        });
        doAnswer(inv -> {
            storedGrants.add(inv.getArgument(0));
            return null;
        }).when(store).grantObject(any());

        var deps = mock(GovernedEntryDependencies.class);
        when(deps.readBuiltinEntries()).thenReturn(List.of());

        var v1Builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:EChart", "EChart", null, List.of(), null),
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:TwoPaneLayout", "TwoPaneLayout", null, List.of(), null))));
        var v1Policies = new ApplicationEntryPolicies(members, store, null, null, deps, null, jdbc, transactions, v1Builtins, null);

        // 1. First boot backfills both SDK components into domain_member_default and records them in baseline.
        assertTrue(v1Policies.reconcileBuiltinEntryDependencies().isEmpty());
        var echartGrant = new ObjectGrant("member-policy", new ObjectTarget(DOMAIN, Kind.COMPONENT, "@ontomato/sdk:EChart"), Verb.USE, null);
        var layoutGrant = new ObjectGrant("member-policy", new ObjectTarget(DOMAIN, Kind.COMPONENT, "@ontomato/sdk:TwoPaneLayout"), Verb.USE, null);
        assertTrue(storedGrants.contains(echartGrant));
        assertTrue(storedGrants.contains(layoutGrant));
        assertEquals(2, baselineRows.size());
        assertTrue(baselineRows.stream().allMatch(r -> ApplicationEntryPolicies.PLATFORM_COMPONENT_DEFAULT_BASELINE_KEY.equals(r[0])));

        // 2. Admin manually revokes EChart; same-version restart does NOT restore it.
        assertTrue(storedGrants.remove(echartGrant));
        assertTrue(v1Policies.reconcileBuiltinEntryDependencies().isEmpty());
        assertFalse(storedGrants.contains(echartGrant));

        // 3. Later version introduces FormFields; only FormFields is backfilled and EChart stays revoked.
        var v2Builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:EChart", "EChart", null, List.of(), null),
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:TwoPaneLayout", "TwoPaneLayout", null, List.of(), null),
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:FormFields", "FormFields", null, List.of(), null))));
        var v2Policies = new ApplicationEntryPolicies(members, store, null, null, deps, null, jdbc, transactions, v2Builtins, null);

        assertTrue(v2Policies.reconcileBuiltinEntryDependencies().isEmpty());
        assertTrue(storedGrants.contains(new ObjectGrant("member-policy",
                new ObjectTarget(DOMAIN, Kind.COMPONENT, "@ontomato/sdk:FormFields"), Verb.USE, null)));
        assertFalse(storedGrants.contains(echartGrant));
        assertEquals(3, baselineRows.size());
    }

    private static JdbcTemplate mockJdbc(List<Object[]> baselineRows, List<String[]> entryGrants) {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject("SELECT to_regclass('object_policy_grant') IS NOT NULL", Boolean.class))
                .thenReturn(Boolean.TRUE);
        doAnswer(inv -> {
            String sql = inv.getArgument(0);
            RowCallbackHandler handler = inv.getArgument(1);
            if (sql.contains("builtin_entry_dependency_baseline")) {
                for (Object[] row : List.copyOf(baselineRows)) {
                    var rs = mock(ResultSet.class);
                    when(rs.getString("entry_key")).thenReturn((String) row[0]);
                    when(rs.getString("object_type")).thenReturn((String) row[1]);
                    when(rs.getString("object_key")).thenReturn((String) row[2]);
                    when(rs.getString("verb")).thenReturn((String) row[3]);
                    handler.processRow(rs);
                }
            }
            return null;
        }).when(jdbc).query(anyString(), any(RowCallbackHandler.class));
        doAnswer(inv -> {
            String sql = inv.getArgument(0);
            RowCallbackHandler handler = inv.getArgument(1);
            Object[] raw = inv.getArguments();
            var wanted = new LinkedHashSet<Object>();
            for (int i = 2; i < raw.length; i++) wanted.add(raw[i]);
            if (sql.contains("object_policy_grant")) {
                for (String[] row : entryGrants) {
                    if (!wanted.contains(row[2])) continue;
                    var rs = mock(ResultSet.class);
                    when(rs.getString("domain_id")).thenReturn(row[0]);
                    when(rs.getString("policy_id")).thenReturn(row[1]);
                    when(rs.getString("target_key")).thenReturn(row[2]);
                    handler.processRow(rs);
                }
            }
            return null;
        }).when(jdbc).query(anyString(), any(RowCallbackHandler.class), any(Object[].class));
        when(jdbc.update(anyString())).thenAnswer(inv -> {
            String sql = inv.getArgument(0);
            if (sql.startsWith("DELETE FROM")) baselineRows.clear();
            return 0;
        });
        when(jdbc.batchUpdate(anyString(), anyList())).thenAnswer(inv -> {
            List<Object[]> batch = inv.getArgument(1);
            baselineRows.addAll(batch);
            return new int[batch.size()];
        });
        return jdbc;
    }
}
