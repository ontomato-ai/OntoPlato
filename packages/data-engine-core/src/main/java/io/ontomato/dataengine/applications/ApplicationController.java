package io.ontomato.dataengine.applications;

import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedProductStorageController;
import io.ontomato.dataengine.productstorage.GovernedProductStorageController.BatchUpsertItem;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Target;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.UpsertInput;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.panelreads.OntologyNeighborScope;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.context.annotation.Bean;
import org.springframework.context.i18n.LocaleContextHolder;

@RestController
@Owned
public class ApplicationController {
    static final String CONNECT_APPLICATION = "applications.connected.create";

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        @Override
        public List<ManagementOperations.Operation> managementOperations() {
            return List.of(new ManagementOperations.Operation(CONNECT_APPLICATION, "Register a connected application", ManagementOperations.Access.CHANGE));
        }
    }

    public static final String PANEL_USES_BY_PANEL = "/platform/applications/panel-uses/by-panel";
    private final ApplicationCatalog catalog;
    private final SaTokenIdentityService identity;
    private final WorkbenchServiceAuthentication authentication;
    private final GovernedProductStorageService products;
    private final TransactionTemplate transactions;
    private final GovernedEntryDependencies dependencies;

    @Autowired
    public ApplicationController(ApplicationCatalog catalog, SaTokenIdentityService identity,
            WorkbenchServiceAuthentication authentication, GovernedProductStorageService products,
            TransactionTemplate transactions, GovernedEntryDependencies dependencies) {
        this.catalog = catalog;
        this.identity = identity;
        this.authentication = authentication;
        this.products = products;
        this.transactions = transactions;
        this.dependencies = dependencies;
    }

    public ApplicationController(ApplicationCatalog catalog, SaTokenIdentityService identity,
            WorkbenchServiceAuthentication authentication, GovernedProductStorageService products, TransactionTemplate transactions) {
        this(catalog, identity, authentication, products, transactions, null);
    }
    private User current() {
        var user = identity.getCurrentUser();
        if (user == null) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        return user;
    }
    public record Connected(String id, ApplicationCatalog.Declaration declaration, String upstream, String upstreamPrefix) {}
    /** Domain applications submit their entry and uses inside their assigned application path. */
    public record PanelEntry(String path, String renderer) {}
    public record PanelRegistration(PanelEntry entry, List<ApplicationPanelUse> panelUses,
                                    ApplicationCatalog.Declaration declaration, List<String> initialOpenEntryIds,
                                    String framePanelId, JsonNode theme, ApplicationCatalog.Delivery delivery,
                                    Boolean allowStandalone, Boolean allowSharing, String category,
                                    String draftOwnerUserId, List<String> draftCoauthorIds) {
        public PanelRegistration(PanelEntry entry, List<ApplicationPanelUse> panelUses,
                                 ApplicationCatalog.Declaration declaration, List<String> initialOpenEntryIds) {
            this(entry, panelUses, declaration, initialOpenEntryIds, null, null, null, null, null, null, null, null);
        }
        public PanelRegistration(PanelEntry entry, List<ApplicationPanelUse> panelUses,
                                 ApplicationCatalog.Declaration declaration, List<String> initialOpenEntryIds,
                                 String framePanelId, JsonNode theme, ApplicationCatalog.Delivery delivery) {
            this(entry, panelUses, declaration, initialOpenEntryIds, framePanelId, theme, delivery, null, null, null, null, null);
        }
        public PanelRegistration(PanelEntry entry, List<ApplicationPanelUse> panelUses,
                                 ApplicationCatalog.Declaration declaration, List<String> initialOpenEntryIds,
                                 String framePanelId, JsonNode theme, ApplicationCatalog.Delivery delivery,
                                 Boolean allowStandalone) {
            this(entry, panelUses, declaration, initialOpenEntryIds, framePanelId, theme, delivery, allowStandalone, null, null, null, null);
        }
        public PanelRegistration(PanelEntry entry, List<ApplicationPanelUse> panelUses,
                                 ApplicationCatalog.Declaration declaration, List<String> initialOpenEntryIds,
                                 String framePanelId, JsonNode theme, ApplicationCatalog.Delivery delivery,
                                 Boolean allowStandalone, String category) {
            this(entry, panelUses, declaration, initialOpenEntryIds, framePanelId, theme, delivery, allowStandalone, null, category, null, null);
        }
        public PanelRegistration(PanelEntry entry, List<ApplicationPanelUse> panelUses,
                                 ApplicationCatalog.Declaration declaration, List<String> initialOpenEntryIds,
                                 String framePanelId, JsonNode theme, ApplicationCatalog.Delivery delivery,
                                 Boolean allowStandalone, String category, String draftOwnerUserId,
                                 List<String> draftCoauthorIds) {
            this(entry, panelUses, declaration, initialOpenEntryIds, framePanelId, theme, delivery,
                allowStandalone, null, category, draftOwnerUserId, draftCoauthorIds);
        }
    }
    public record CatalogueFormTarget(String kind, String id, String objectType, String primaryKey) {}
    public record CatalogueFormRequest(String section, CatalogueFormTarget target, JSONObject values, String changedField, String entryId) {
        public CatalogueFormRequest(String section, CatalogueFormTarget target, JSONObject values, String changedField) {
            this(section, target, values, changedField, null);
        }
    }
    public record IdentityUpdate(Map<String, String> names, Map<String, String> descriptions, String icon,
                                 Boolean allowStandalone, Boolean allowSharing) {
        public IdentityUpdate(Map<String, String> names, Map<String, String> descriptions, String icon) {
            this(names, descriptions, icon, null, null);
        }
        public IdentityUpdate(Map<String, String> names, Map<String, String> descriptions, String icon, Boolean allowStandalone) {
            this(names, descriptions, icon, allowStandalone, null);
        }
    }

    @GetMapping("/platform/applications/catalogue")
    public R<JSONObject> catalogue(@RequestParam(defaultValue = "") String search,
            @RequestParam(defaultValue = "visible") String scope, @RequestParam(required = false) String cursor,
            @RequestParam(required = false) Integer page,
            @RequestParam(defaultValue = "30") int size, @RequestParam(defaultValue = "id") String sort,
            @RequestParam(defaultValue = "false") boolean countOnly, Locale locale) {
        User user = current();
        return R.of(countOnly ? catalog.catalogueCount(user)
                : catalog.catalogue(user, search, scope, cursor, page, size, sort, locale));
    }

    @Bean
    WorkbenchPanelRead applicationPanelCount() {
        return new WorkbenchPanelRead("platform:Application", "count", (subject, parameters) ->
            catalog.catalogueCount(subject).fluentPut("rows", List.of()));
    }

    @Bean
    WorkbenchPanelRead applicationPanelNavigation() {
        return new WorkbenchPanelRead("platform:Application", "navigation", (subject, parameters) ->
            catalog.visible(subject));
    }

    @Bean
    WorkbenchPanelRead applicationScheduleTargets() {
        return new WorkbenchPanelRead("platform:Application", "scheduleTargets", (subject, parameters) ->
            catalog.scheduleTargets(subject));
    }

    @Bean
    WorkbenchPanelRead applicationBuilderProjects() {
        return new WorkbenchPanelRead("platform:Application", "builderProjects", (subject, parameters) -> {
            if (!(parameters.getOrDefault("search", "") instanceof String search))
                throw ApplicationCatalog.bad("Application search must be text");
            return catalog.builderProjects(subject, search);
        });
    }

    @Bean
    WorkbenchPanelRead applicationBuilderProjectMetadata() {
        return new WorkbenchPanelRead("platform:Application", "builderProjectMetadata", (subject, parameters) -> {
            if (!(parameters.get("primaryKey") instanceof String id) || id.isBlank())
                throw ApplicationCatalog.bad("An application ID is required");
            return catalog.builderProjectMetadata(id, subject, LocaleContextHolder.getLocale());
        });
    }

    @Bean
    WorkbenchPanelRead applicationPanelNavigationCount() {
        return new WorkbenchPanelRead("platform:Application", "navigationCount", (subject, parameters) ->
            catalog.navigationCount(subject));
    }

    @Bean
    WorkbenchPanelRead applicationPanelNeighbors() {
        return new WorkbenchPanelRead("platform:OntologyType", "application.uses-panel", (subject, parameters) ->
            catalog.panelNeighborFacts(subject, OntologyNeighborScope.parse(parameters, "platform:Application", "platform:ProductPanel"),
                !Boolean.FALSE.equals(parameters.get("includeLinks"))));
    }

    @Bean
    WorkbenchPanelRead applicationPanelQuery() {
        return new WorkbenchPanelRead("platform:Application", "query", (subject, parameters) ->
            catalog.catalogue(subject, (String) parameters.getOrDefault("search", ""), (String) parameters.getOrDefault("scope", "visible"),
                (String) parameters.get("cursor"), (Integer) parameters.get("page"), (Integer) parameters.getOrDefault("size", 30),
                (String) parameters.getOrDefault("sort", "id"), LocaleContextHolder.getLocale()));
    }

    @Bean
    WorkbenchPanelRead applicationPanelRecord() {
        return applicationDetailRead("record", catalog::cataloguePanelRecord);
    }

    @Bean
    WorkbenchPanelRead applicationBuilderProjectRecord() {
        return applicationDetailRead("builderProjectRecord", catalog::builderProjectRecord);
    }

    @Bean
    WorkbenchPanelRead applicationDeleteAvailability() {
        return applicationDetailRead("deleteAvailability", catalog::catalogueDeleteAvailability);
    }

    @Bean
    WorkbenchPanelRead applicationPanelUsedPanels() {
        return applicationDetailRead("usedPanels", catalog::catalogueUsedPanels);
    }

    @Bean
    WorkbenchPanelRead applicationPanelReferenceGraph() {
        return applicationDetailRead("referenceGraph", catalog::catalogueReferenceGraph);
    }

    @Bean
    WorkbenchPanelRead applicationPanelEntries() {
        return applicationEntriesRead("entries");
    }

    @Bean
    WorkbenchPanelRead applicationPanelEntryRows() {
        return applicationEntriesRead("entryRows");
    }

    private WorkbenchPanelRead applicationEntriesRead(String name) {
        return applicationDetailRead(name, (id, subject, locale) -> catalog.cataloguePanelEntries(id, subject, locale, "entryRows".equals(name)));
    }

    @FunctionalInterface
    private interface ApplicationDetailReader {
        JSONObject read(String id, SubjectContext subject, Locale locale);
    }

    private WorkbenchPanelRead applicationDetailRead(String name, ApplicationDetailReader reader) {
        return new WorkbenchPanelRead("platform:Application", name, (subject, parameters) -> {
            if (!(parameters.get("primaryKey") instanceof String id) || id.isBlank())
                throw ApplicationCatalog.bad("An application ID is required");
            return reader.read(id, subject, LocaleContextHolder.getLocale());
        });
    }

    @Bean
    WorkbenchPanelRead applicationPanelForm(ObjectMapper json) {
        return new WorkbenchPanelRead("platform:Application", "form", (subject, parameters) -> {
            var input = new JSONObject(parameters);
            if (!(input.get("target") instanceof Map<?, ?> target) || !"object".equals(target.get("kind"))
                    || input.containsKey("values") && !(input.get("values") instanceof Map<?, ?>))
                throw ApplicationCatalog.bad("An application object form target and optional values object are required");

            var locale = LocaleContextHolder.getLocale();
            var formTarget = input.getJSONObject("target").toJavaObject(CatalogueFormTarget.class);
            var section = (String) input.get("section");
            var entryId = (String) input.get("entryId");
            var values = input.getJSONObject("values");
            if (Boolean.TRUE.equals(input.get("mergeCurrentValues"))) {
                if (values == null || "create".equals(section))
                    throw ApplicationCatalog.bad("Only an edit form with values can merge current values");
                var current = catalog.catalogueForm(new CatalogueFormRequest(section, formTarget, null, null, entryId), subject, locale);
                // Use the same JSON shape as the HTTP form, including nested entry records.
                var merged = json.convertValue(current.get("values"), JSONObject.class);
                merged.putAll(values);
                values = merged;
            }
            return catalog.catalogueForm(new CatalogueFormRequest(
                section, formTarget, values, (String) input.get("changedField"), entryId), subject, locale);
        });
    }

    @GetMapping("/platform/applications/catalogue/{id}")
    public R<JSONObject> catalogueRecord(@PathVariable String id, Locale locale) {
        return R.of(catalog.catalogueRecord(id, current(), locale));
    }

    @GetMapping(value = "/platform/applications/catalogue/{id}", params = "purpose=builder-snapshot")
    public R<JSONObject> builderSnapshot(@PathVariable String id, Locale locale) {
        return R.of(catalog.builderProjectRecord(id, current(), locale, true));
    }

    @GetMapping(value = "/platform/applications/catalogue/{id}", params = "purpose=builder-edit")
    public R<JSONObject> builderEdit(@PathVariable String id, Locale locale) {
        return R.of(catalog.builderProjectRecord(id, current(), locale, false));
    }

    @ExceptionHandler(AgentHttpException.class)
    public ResponseEntity<JSONObject> builderReadFailure(AgentHttpException failure) {
        return ResponseEntity.status(failure.status()).body(JSONObject.of("code", failure.code(), "message", failure.getMessage()));
    }


    @PostMapping("/platform/applications/catalogue/form")
    public R<JSONObject> catalogueForm(@RequestBody CatalogueFormRequest body, Locale locale) {
        return R.of(catalog.catalogueForm(body, current(), locale));
    }

    @ManagementEndpoint(value = ObjectSave.APPLICATION, enforced = false)
    @PostMapping(ApplicationPanelOperations.INTERNAL_WRITE + "/prepare")
    public JSONObject preparePanelOperation(@PathVariable String operation, @RequestBody ApplicationPanelOperations.Call call,
            HttpServletRequest request, Locale locale) {
        authentication.authenticate(request);
        return ApplicationPanelOperations.prepare(catalog, current(), locale, operation, call);
    }

    @PostMapping(ApplicationPanelOperations.INTERNAL_WRITE + "/commit")
    public JSONObject commitPanelOperation(@PathVariable String operation, @RequestBody ApplicationPanelOperations.Commit body,
            HttpServletRequest request, Locale locale) {
        authentication.authenticate(request);
        return ApplicationPanelOperations.commit(catalog, current(), locale, operation, body);
    }

    @PostMapping(ApplicationPanelOperations.LABEL)
    public R<JSONObject> catalogueOperationLabel(@PathVariable String operation,
            @RequestBody ApplicationPanelOperations.Call call, Locale locale) {
        return R.of(ApplicationPanelOperations.label(catalog, current(), locale, operation, call));
    }

    @GetMapping("/platform/applications/{id}/legacy-maintenance")
    public R<?> legacyMaintenance(@PathVariable String id) {
        return R.of(Map.of("legacyWritable", catalog.legacyMaintenance(id, current())));
    }

    @ManagementEndpoint(value = ObjectSave.APPLICATION, enforced = false)
    @PutMapping("/platform/applications/{id}/identity")
    public R<IdentityUpdate> updateIdentity(@PathVariable String id, @RequestBody IdentityUpdate body) {
        return R.of(catalog.updateIdentity(id, body, current()));
    }

    @GetMapping("/platform/applications/resolve-entry")
    public R<JSONObject> resolveEntry(@RequestParam(required = false) String path,
            @RequestParam(required = false) String applicationId, @RequestParam(required = false) String useId) {
        if (path != null && applicationId == null && useId == null)
            return R.of(catalog.resolveEntry(path, current()));
        if (path == null && applicationId != null && !applicationId.isBlank() && useId != null && !useId.isBlank())
            return R.of(catalog.resolveEntry(applicationId, useId, current()));
        throw ApplicationCatalog.bad("Supply either path or both applicationId and useId");
    }

    @GetMapping("/platform/applications/registered-entry")
    public R<JSONObject> registeredEntry(HttpServletRequest request, @RequestParam String applicationId,
            @RequestParam String useId) {
        authentication.authenticate(request);
        return R.of(catalog.registeredEntry(applicationId, useId, current()));
    }

    @GetMapping("/platform/applications/{id}/panel-uses")
    public R<JSONObject> panelUses(@PathVariable String id) { return R.of(catalog.panelUses(id, current())); }
    @GetMapping(value = "/platform/applications/{id}/panel-uses", params = "purpose=management")
    public R<JSONObject> managePanelUses(@PathVariable String id) {
        return R.of(catalog.managePanelUses(id, current()));
    }

    public record SourcePublication(PanelRegistration registration, ApplicationPanelReferences.ValidatedReferences validation,
            List<BatchUpsertItem> products, List<Target> declaredOwnedTargets) {}
    public record RelocateSourceRequest(PanelEntry entry, List<ApplicationPanelUse> panelUses,
                                        String framePanelId, ApplicationCatalog.Delivery delivery,
                                        List<String> ownedPanelIds, List<String> ownedProjectionIds) {}

    @PostMapping("/internal/platform/applications/{id}/local-write")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void requireLocalWrite(@PathVariable String id, HttpServletRequest request) {
        authentication.authenticate(request);
        catalog.requireLocalWrite(id, current());
    }

    @PostMapping("/internal/platform/applications/{id}/relocate")
    public R<ApplicationRelocation.Plan> relocateSource(@PathVariable String id, @RequestBody RelocateSourceRequest body,
            HttpServletRequest request) {
        authentication.authenticate(request);
        return R.of(catalog.relocatePanelSource(id, body, current()));
    }

    @ManagementEndpoint(value = ObjectSave.APPLICATION, enforced = false)
    @PostMapping("/internal/platform/applications/{id}/source-publication")
    public R<JSONObject> prepareSourcePublication(@PathVariable String id, @RequestBody PanelRegistration body,
            @RequestParam(defaultValue = "false") boolean create, HttpServletRequest request) {
        authentication.authenticate(request);
        return R.of(catalog.preparePanelSource(id, body, current(), create));
    }

    @PostMapping("/internal/platform/applications/{id}/entry-resolution")
    public R<JSONObject> candidateEntryResolution(@PathVariable String id, @RequestBody PanelRegistration body,
            @RequestParam(required = false) String entryId, HttpServletRequest request) {
        authentication.authenticate(request);
        return R.of(catalog.candidateEntryResolution(id, body, entryId, current()));
    }

    @ManagementEndpoint(value = ObjectSave.APPLICATION, enforced = false)
    @PutMapping("/internal/platform/applications/{id}/source-publication")
    public R<JSONObject> publishValidatedSource(@PathVariable String id, @RequestBody SourcePublication body,
            @RequestParam(defaultValue = "false") boolean create, HttpServletRequest request) {
        authentication.authenticate(request);
        var user = current();
        var domain = user.getDomainId();
        var upserts = body.products() == null ? List.<UpsertInput>of() : body.products().stream().map(item -> {
            if (item == null) throw ApplicationCatalog.bad("A product is required.");
            return item.applicationProduct(domain, id);
        }).toList();
        var targets = body.declaredOwnedTargets() == null ? List.<Target>of() : body.declaredOwnedTargets();
        GovernedProductStorageController.requireApplicationTargets(targets);
        return transactions.execute(tx -> {
            catalog.lockCatalog();
            if (upserts.isEmpty() && targets.isEmpty()) {
                return R.of(catalog.publishValidatedPanelSource(id, body.registration(), user, create, body.validation()));
            }
            Runnable writeProducts = () -> products.publishApplicationProducts(
                    domain, id, upserts, targets, catalog.productPublicationSubject(user));
            ApplicationCatalog.MarketEntryPublication initialOpening = upserts.isEmpty() || dependencies == null ? null
                    : (author, openingIds, roots) -> {
                        var candidates = dependencies.readCandidates(domain, roots).stream().map(entry ->
                                new AuthorizationPolicies.EntryContentCandidates(entry.entryKey(), entry.dependencies().stream()
                                        .filter(dep -> !dep.missingTarget())
                                        .map(ApplicationController::openingFact).toList())).toList();
                        return catalog.openInitialEntries(author, openingIds, candidates);
                    };
            return R.of(catalog.publishValidatedPanelSource(id, body.registration(), user, create, body.validation(),
                    writeProducts, initialOpening));
        });
    }

    private static AuthorizationPolicies.EntryContentFact openingFact(GovernedEntryDependencies.Dependency dep) {
        var kind = AuthorizationTypes.Kind.valueOf(dep.objectType());
        var verb = AuthorizationTypes.Verb.valueOf(dep.verb());
        var scope = kind == AuthorizationTypes.Kind.ACTION && verb == AuthorizationTypes.Verb.EXECUTE ? GrantScope.ALL : null;
        return new AuthorizationPolicies.EntryContentFact(kind, dep.objectKey(), verb, scope, null, dep.objectKey());
    }

    @DeleteMapping("/platform/applications/{id}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(@PathVariable String id) {
        catalog.deleteDomainApplication(id, current());
    }

    @Bean
    WorkbenchPanelRead productPanelUsedByRows() {
        return productPanelUsers("usedByRows");
    }

    @Bean
    WorkbenchPanelRead productPanelReferenceGraph() {
        return productPanelUsers("referenceGraph");
    }

    private WorkbenchPanelRead productPanelUsers(String name) {
        return new WorkbenchPanelRead("platform:ProductPanel", name, (subject, parameters) -> {
            if (!(parameters.get("primaryKey") instanceof String id) || id.isBlank())
                throw ApplicationCatalog.bad("A panel ID is required");
            return catalog.panelUsesByPanel(subject.identity().domainId(), id);
        });
    }

    @GetMapping(PANEL_USES_BY_PANEL)
    public R<ApplicationCatalog.PanelUsers> panelUsesByPanel(HttpServletRequest request,
            @RequestParam String domainId, @RequestParam String panelId) {
        authentication.authenticate(request);
        if (domainId.isBlank() || panelId.isBlank()) throw ApplicationCatalog.bad("A domain and panel are required");
        return R.of(catalog.panelUsesByPanel(domainId, panelId));
    }

    @PostMapping("/platform/applications/connected")
    @Owned
    public R<JSONObject> connected(@RequestBody Connected body) {
        return R.of(catalog.connected(body.id(), body.declaration(), body.upstream(), body.upstreamPrefix(), current()));
    }
    @GetMapping(value = "/platform/applications", params = "purpose=navigation")
    public R<?> navigation(@RequestParam(defaultValue = "false") boolean countOnly) {
        var user = current();
        return R.of(countOnly ? catalog.navigationCount(user) : catalog.visible(user));
    }

    @GetMapping("/platform/applications")
    public R<?> list(@RequestParam(defaultValue="navigation") String purpose) {
        if (!purpose.equals("schedules")) return navigation(false);
        return R.of(catalog.scheduleTargets(current()));
    }
    @GetMapping("/platform/applications/{id}")
    public R<?> get(@PathVariable String id) {
        return R.of(catalog.view(id, current()));
    }
    public record IconUpdate(String icon) {}
    @ManagementEndpoint(value = ObjectSave.APPLICATION, enforced = false)
    @PutMapping("/platform/applications/{id}/icon") public R<?> updateIcon(@PathVariable String id,@RequestBody IconUpdate body){catalog.updateIcon(id,body.icon(),current());return R.of(Map.of("icon",body.icon()));}
}
