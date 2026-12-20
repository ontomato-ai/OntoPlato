package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.ListInput;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.ListResult;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.PolicyCatalogInput;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.PolicyCatalogItem;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.PolicyCatalogResult;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.StoredRecord;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.PolicyEntryRoots;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

class PermissionPolicyFormSnapshotSvcTest {
    private static final String DOMAIN = "d1";
    private static final SubjectContext SUBJECT = new SubjectContext(
            new VerifiedIdentity(DOMAIN, "admin", CredentialLimit.UNRESTRICTED),
            null, Map.of(), Set.of(), Set.of());

    private final PermissionPolicyGovernancePanelSvc policies = mock(PermissionPolicyGovernancePanelSvc.class);
    private final PolicyEntryRoots entryRoots = mock(PolicyEntryRoots.class);
    private final GovernedEntryDependencies entryDependencies = mock(GovernedEntryDependencies.class);
    private final GovernedProductStorageService productStorage = mock(GovernedProductStorageService.class);
    private final PermissionPolicyFormSnapshotSvc service = new PermissionPolicyFormSnapshotSvc(
            policies, entryRoots, entryDependencies, productStorage);

    @Test
    void readFormRunsInRepeatableReadTransaction() throws Exception {
        var method = PermissionPolicyFormSnapshotSvc.class.getMethod("readForm",
                SubjectContext.class, String.class, JSONObject.class, JSONObject.class,
                GovernancePanelCopy.class, Locale.class);
        var tx = method.getAnnotation(Transactional.class);
        assertNotNull(tx);
        assertTrue(tx.readOnly());
        assertEquals(Isolation.REPEATABLE_READ, tx.isolation());
    }

    @Test
    void nonObjectPoliciesSkipCatalogReconciliationAndEntryDependencySnapshotEvenWhenDraftAttemptsTypeChange() {
        // Even if a submitted draft overrides values.postType to 3 on a saved management policy,
        // formWithCatalog only invokes the catalog supplier for persisted OBJECT policies.
        var wildcards = List.of(Map.of("kind", "ENTRY", "targetKey", "*", "verb", "ENTER"));
        var form = JSONObject.of("values", JSONObject.of("postType", 3, "wildcardObjectGrants", wildcards));
        when(policies.formWithCatalog(eq(SUBJECT), eq("p1"), any(), any(), any())).thenReturn(form);

        var result = service.readForm(SUBJECT, "p1", JSONObject.of("postType", 3), new JSONObject(),
                GovernancePanelCopy.of("en"), Locale.ENGLISH);

        assertEquals(Map.of("form", form), result);
        verifyNoInteractions(productStorage, entryRoots, entryDependencies);
    }

    @Test
    void objectPoliciesReconcileCatalogAndReturnEntryDependenciesFromSameSnapshot() {
        var incomingCatalog = JSONObject.of(
                "panels", JSONArray.of(JSONObject.of("id", "stale-panel", "label", "Stale")),
                "agents", JSONArray.of(
                        JSONObject.of("id", "agent-live", "label", "Localized assistant", "description", "Help"),
                        JSONObject.of("id", "agent-deleted", "label", "Deleted agent")));

        when(productStorage.policyCatalog(new PolicyCatalogInput(DOMAIN, "zh-CN", true)))
                .thenReturn(new PolicyCatalogResult(
                        List.of(new PolicyCatalogItem("panel-fresh", "新面板", "说明", "owner-1")),
                        List.of(new PolicyCatalogItem("proj-fresh", "新投影", null, null)),
                        List.of(new PolicyCatalogItem("@acme/pkg:Card", "@acme/pkg:Card", null, null))));
        when(productStorage.list(new ListInput(DOMAIN, false, Kind.AGENT, null, null, null, false, false, null)))
                .thenReturn(new ListResult(List.of(
                        new StoredRecord(DOMAIN, Kind.AGENT, "agent-live", null, "Assistant", "ACTIVE", 1, "1", null, null, null, null),
                        new StoredRecord(DOMAIN, Kind.AGENT, "agent-new", "owner-2", "New Agent", "ACTIVE", 1, "1", null, null, null, null)), 2));

        var capturedCatalog = new JSONObject[1];
        var wildcards = List.of(Map.of("kind", "ENTRY", "targetKey", "*", "verb", "ENTER"));
        var form = JSONObject.of("values", JSONObject.of("postType", 3, "wildcardObjectGrants", wildcards));
        when(policies.formWithCatalog(eq(SUBJECT), eq("p3"), any(), any(), any())).thenAnswer(invocation -> {
            Supplier<JSONObject> supplier = invocation.getArgument(3);
            capturedCatalog[0] = supplier.get();
            return form;
        });

        var roots = new PolicyEntryRoots.EntryRootsResult("p3", List.of(), List.of(), Set.of(), Map.of(),
                List.of(), List.of());
        var deps = List.of(new GovernedEntryDependencies.Entry("app/home", null, List.of()));
        when(entryRoots.read(SUBJECT, "p3", Set.of(), Locale.SIMPLIFIED_CHINESE)).thenReturn(roots);
        when(entryDependencies.readRegistered(DOMAIN, Set.of())).thenReturn(deps);

        var result = service.readForm(SUBJECT, "p3", null, incomingCatalog,
                GovernancePanelCopy.of("zh-CN"), Locale.SIMPLIFIED_CHINESE);

        assertEquals(roots, result.get("entryRoots"));
        assertEquals(deps, result.get("entryDependencies"));
        assertFalse(result.containsKey("wildcardObjectGrants"));
        assertEquals(wildcards, ((JSONObject) result.get("form")).getJSONObject("values").get("wildcardObjectGrants"));
        assertEquals(JSONArray.of(JSONObject.of("id", "panel-fresh", "label", "新面板", "description", "说明", "ownerId", "owner-1")),
                capturedCatalog[0].getJSONArray("panels"));
        assertEquals(JSONArray.of(JSONObject.of("id", "proj-fresh", "label", "新投影")),
                capturedCatalog[0].getJSONArray("projections"));
        assertEquals(JSONArray.of(JSONObject.of("id", "@acme/pkg:Card", "label", "@acme/pkg:Card")),
                capturedCatalog[0].getJSONArray("components"));
        assertEquals(JSONArray.of(
                JSONObject.of("id", "agent-live", "label", "Localized assistant", "description", "Help"),
                JSONObject.of("id", "agent-new", "label", "New Agent", "ownerId", "owner-2")),
                capturedCatalog[0].getJSONArray("agents"));
    }
}
