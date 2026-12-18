package io.ontomato.dataengine.service.sys.panel;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.ListInput;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.PolicyCatalogInput;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.PolicyCatalogItem;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.PolicyEntryRoots;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

/**
 * Reads an entry-and-object permission policy form together with its entry roots, compiled entry
 * dependencies, and product/agent catalog inside a single repeatable-read database snapshot so
 * concurrent object publication, installation, or deletion cannot desynchronize {@code objectCatalog}
 * from {@code missingTarget} verdicts.
 */
@Service
public class PermissionPolicyFormSnapshotSvc {
    private final PermissionPolicyGovernancePanelSvc policies;
    private final PolicyEntryRoots entryRoots;
    private final GovernedEntryDependencies entryDependencies;
    private final GovernedProductStorageService productStorage;

    public PermissionPolicyFormSnapshotSvc(
            PermissionPolicyGovernancePanelSvc policies,
            PolicyEntryRoots entryRoots,
            GovernedEntryDependencies entryDependencies,
            GovernedProductStorageService productStorage) {
        this.policies = policies;
        this.entryRoots = entryRoots;
        this.entryDependencies = entryDependencies;
        this.productStorage = productStorage;
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public Map<String, Object> readForm(
            SubjectContext subject,
            String policyId,
            JSONObject draft,
            JSONObject workbenchCatalog,
            GovernancePanelCopy copy,
            Locale locale) {
        String domainId = subject.identity().domainId();
        boolean[] objectPolicy = {false};
        JSONObject form = policies.formWithCatalog(subject, policyId, draft, () -> {
            objectPolicy[0] = true;
            return reconcileCatalog(domainId, copy.tag(), workbenchCatalog);
        }, copy);
        if (objectPolicy[0]) {
            return Map.of(
                    "form", form,
                    "wildcardObjectGrants", form.getJSONObject("values").get("wildcardObjectGrants"),
                    "entryRoots", entryRoots.read(subject, policyId, Set.of(), locale),
                    "entryDependencies", entryDependencies.readRegistered(domainId, Set.of()));
        }
        return Map.of("form", form);
    }

    private JSONObject reconcileCatalog(String domainId, String locale, JSONObject workbenchCatalog) {
        var products = productStorage.policyCatalog(new PolicyCatalogInput(domainId, locale, true));
        var storedAgents = productStorage.list(new ListInput(
                domainId, false, Kind.AGENT, null, null, null, false, false, null)).items();
        var incomingAgents = new LinkedHashMap<String, JSONObject>();
        if (workbenchCatalog != null) {
            JSONArray rawAgents = workbenchCatalog.getJSONArray("agents");
            if (rawAgents != null) {
                for (int i = 0; i < rawAgents.size(); i++) {
                    JSONObject item = rawAgents.getJSONObject(i);
                    String id = item == null ? null : item.getString("id");
                    if (id != null && !id.isBlank()) {
                        incomingAgents.put(id, item);
                    }
                }
            }
        }
        JSONArray agents = new JSONArray(storedAgents.size());
        for (var row : storedAgents) {
            JSONObject localized = incomingAgents.get(row.id());
            if (localized != null) {
                agents.add(localized);
            } else {
                String label = row.name() != null && !row.name().isBlank() ? row.name().trim() : row.id();
                JSONObject item = JSONObject.of("id", row.id(), "label", label);
                if (row.ownerId() != null && !row.ownerId().isBlank()) item.put("ownerId", row.ownerId());
                agents.add(item);
            }
        }
        return JSONObject.of(
                "panels", toCatalogArray(products.panels()),
                "projections", toCatalogArray(products.projections()),
                "components", toCatalogArray(products.components()),
                "agents", agents);
    }

    private static JSONArray toCatalogArray(List<PolicyCatalogItem> items) {
        JSONArray array = new JSONArray(items.size());
        for (var item : items) {
            JSONObject row = JSONObject.of("id", item.id(), "label", item.label());
            if (item.description() != null) row.put("description", item.description());
            if (item.ownerId() != null) row.put("ownerId", item.ownerId());
            array.add(row);
        }
        return array;
    }
}
