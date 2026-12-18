package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
@RequestMapping("/internal/product-storage")
public class GovernedProductStorageController {
    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final AuthorizationService authorization;
    private final GovernedProductStorageService storage;
    private final GovernedProductGraph graph;

    GovernedProductStorageController(WorkbenchServiceAuthentication workbench, SaTokenIdentityService identity,
            AuthorizationService authorization, GovernedProductStorageService storage, GovernedProductGraph graph) {
        this.workbench = workbench;
        this.identity = identity;
        this.authorization = authorization;
        this.storage = storage;
        this.graph = graph;
    }

    @org.springframework.beans.factory.annotation.Autowired
    private PersonalProductStorage personal;
    @org.springframework.beans.factory.annotation.Autowired
    private io.ontomato.dataengine.service.QueryAccessService queryAccess;

    @PostMapping("/personal/get")
    public PersonalProductStorage.GetResult personalGet(HttpServletRequest request, @RequestBody PersonalProductStorage.Get input) {
        workbench.authenticate(request);
        return personal.get(queryAccess.personalAccess(request), input);
    }

    @PostMapping("/personal/list")
    public ListResult personalList(HttpServletRequest request, @RequestBody PersonalProductStorage.ListInput input) {
        workbench.authenticate(request);
        return personal.list(queryAccess.personalAccess(request), input);
    }

    @PostMapping("/personal/batch-upsert")
    public PersonalProductStorage.BatchResult personalBatchUpsert(HttpServletRequest request, @RequestBody PersonalProductStorage.Batch input)
            throws Exception {
        workbench.authenticate(request);
        return personal.batchUpsert(queryAccess.personalAccess(request), input, LocaleContextHolder.getLocale().toLanguageTag());
    }

    @PostMapping("/personal/delete")
    public PersonalProductStorage.DeleteResult personalDelete(HttpServletRequest request, @RequestBody PersonalProductStorage.Delete input) {
        workbench.authenticate(request);
        return personal.delete(queryAccess.personalAccess(request), input);
    }

    @PostMapping("/get")
    public GetResult get(HttpServletRequest request, @RequestBody GetInput input) {
        workbench.authenticate(request);
        requireDomain(input.domainId());
        if (input.kind() == null || input.ids() == null || input.ids().stream().anyMatch(GovernedProductStorageController::blank)
                || (input.knownRevisions() != null && input.knownRevisions().values().stream()
                        .anyMatch(version -> version == null || version.revision() < 1)))
            throw badRequest("A kind, IDs and valid known revisions are required.");
        return storage.get(input);
    }

    @PostMapping("/revisions")
    public Items revisions(HttpServletRequest request, @RequestBody RevisionsInput input) {
        workbench.authenticate(request);
        requireDomain(input.domainId());
        requireTargets(input.targets());
        if (Boolean.TRUE.equals(input.includePersonal())) {
            var actor = queryAccess.personalAccess(request).verifiedIdentity();
            if (!actor.domainId().equals(input.domainId()))
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The product must be in your domain.");
            return storage.revisionsWithPersonal(input, actor.userId());
        }
        return storage.revisions(input);
    }

    @PostMapping("/list")
    public ListResult list(HttpServletRequest request, @RequestBody ListInput input) {
        workbench.authenticate(request);
        if (!input.allDomains()) requireDomain(input.domainId());
        if (input.kind() == null || (input.limit() != null && input.limit() < 1))
            throw badRequest("A kind and valid limit are required.");
        var target = input.targetFilter();
        if (target != null && (target.targetKind() == null || target.targetIds() == null
                || target.targetIds().stream().anyMatch(GovernedProductStorageController::blank)))
            throw badRequest("A target kind and IDs are required.");
        return storage.list(input);
    }

    @ManagementEndpoint(value = {ObjectSave.PANEL, ObjectSave.PROJECTION, ObjectSave.COMPONENT, ObjectSave.AGENT}, enforced = false)
    @PostMapping("/upsert")
    public UpsertResult upsert(HttpServletRequest request, @RequestBody UpsertInput input) {
        workbench.authenticate(request);
        requireDomain(input.domainId());
        requireUpsert(input);
        var subject = needsSubject(input) ? actor(request, input.domainId()) : null;
        return storage.upsert(input, subject);
    }

    @ManagementEndpoint(value = {ObjectSave.PANEL, ObjectSave.PROJECTION, ObjectSave.COMPONENT, ObjectSave.AGENT}, enforced = false)
    @PostMapping("/batch-upsert")
    public BatchResult batchUpsert(HttpServletRequest request, @RequestBody BatchInput input) {
        workbench.authenticate(request);
        requireDomain(input.domainId());
        if (input.items() == null) throw badRequest("An items array is required.");
        for (var item : input.items()) {
            requireUpsert(item);
            if (item.domainId() != null && !input.domainId().equals(item.domainId()))
                throw badRequest("Batch items must be in the batch domain.");
        }
        boolean enforce = input.enforceUserAuthorization() || input.items().stream().anyMatch(GovernedProductStorageController::needsSubject);
        return storage.batchUpsert(input, enforce ? actor(request, input.domainId()) : null);
    }

    @PostMapping("/delete")
    public DeleteResult delete(HttpServletRequest request, @RequestBody DeleteInput input) {
        workbench.authenticate(request);
        requireDomain(input.domainId());
        requireTarget(input.kind(), input.id());
        if (input.expectedRevision() != null && input.expectedRevision() < 1)
            throw badRequest("A positive expected revision is required.");
        if (input.cascadeAllowedProjectionIds() != null
                && input.cascadeAllowedProjectionIds().stream().anyMatch(GovernedProductStorageController::blank))
            throw badRequest("Cascade allowed projection IDs cannot be blank.");
        if (input.cascadeExcludedProjectionIds() != null
                && input.cascadeExcludedProjectionIds().stream().anyMatch(GovernedProductStorageController::blank))
            throw badRequest("Cascade excluded projection IDs cannot be blank.");
        if (input.ignoreReferrers() != null) requireTargets(input.ignoreReferrers());
        return storage.delete(input, input.enforceUserAuthorization() ? actor(request, input.domainId()) : null);
    }

    @PostMapping("/references/used-by")
    public UsedBy usedBy(HttpServletRequest request, @RequestBody UsedByInput input) {
        workbench.authenticate(request);
        if (input.filterByViewer() && input.allDomains())
            throw badRequest("Viewer filtering requires a single domain.");
        if (!input.allDomains()) requireDomain(input.domainId());
        if (input.targetKind() == null || blank(input.targetId())) throw badRequest("A reference target is required.");
        return storage.usedBy(input, input.filterByViewer() ? actor(request, input.domainId()) : null);
    }

    @PostMapping("/migrate-owner-apps")
    public MigrateOwnerAppsResult migrateOwnerApps(HttpServletRequest request, @RequestBody MigrateOwnerAppsInput input) {
        workbench.authenticate(request);
        if (input == null) throw badRequest("A migration payload is required.");
        requireDomain(input.domainId());
        if (input.items() == null) throw badRequest("An items array is required.");
        for (var item : input.items()) {
            if (item == null || (item.kind() != Kind.PANEL && item.kind() != Kind.PROJECTION)
                    || blank(item.id()) || blank(item.appId())) {
                throw badRequest("Each migration item requires kind PANEL or PROJECTION, id, and appId.");
            }
        }
        return storage.migrateOwnerApps(input);
    }

    @PostMapping("/policy-catalog")
    public PolicyCatalogResult policyCatalog(HttpServletRequest request, @RequestBody PolicyCatalogInput input) {
        workbench.authenticate(request);
        requireDomain(input.domainId());
        return storage.policyCatalog(input);
    }

    @PostMapping("/product-graph")
    public GovernedProductGraph.Facts productGraph(HttpServletRequest request, @RequestBody GraphInput input) {
        workbench.authenticate(request);
        requireDomain(input.domainId());
        var subject = actor(request, input.domainId());
        if (blank(input.locale())) return graph.read(subject, request);
        var previous = LocaleContextHolder.getLocaleContext();
        LocaleContextHolder.setLocale(Locale.forLanguageTag(input.locale()));
        try {
            return graph.read(subject, request);
        } finally {
            LocaleContextHolder.setLocaleContext(previous);
        }
    }

    @ExceptionHandler(GovernedProductStorageService.Conflict.class)
    ResponseEntity<Map<String, Object>> storageError(GovernedProductStorageService.Conflict failure) {
        return ResponseEntity.status(failure.status).body(failure.body());
    }

    private SubjectContext actor(HttpServletRequest request, String domain) {
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null)
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Normal user authentication is required.");
        var user = identity.getCurrentUser();
        if (user == null || !user.isEnable() || blank(user.getId()) || blank(user.getDomainId()))
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "An active user in a domain is required.");
        if (!domain.equals(user.getDomainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The product must be in your domain.");
        return authorization.resolveSubject(new VerifiedIdentity(domain, identity.workbenchSubjectId(user),
                QueryGrantService.limit(request), identity.interactiveLogin(request, user))).withJavaUserId(user.getId());
    }

    public record BatchUpsertItem(String id, Kind kind, String ownerId, String ownerAppId, String name, String status,
            Integer expectedRevision, JsonNode definition, List<Reference> references, FirstPublication firstPublication,
            boolean enforceUserAuthorization) {
        public UpsertInput applicationProduct(String domainId, String appId) {
            var input = new UpsertInput(domainId, kind, id, ownerId, appId, name, status, expectedRevision,
                    definition, references, firstPublication, enforceUserAuthorization);
            requireUpsert(input);
            return input;
        }
    }

    public static void requireApplicationTargets(List<Target> targets) {
        requireTargets(targets);
        for (var target : targets) {
            if (target.kind() != Kind.PANEL && target.kind() != Kind.PROJECTION)
                throw badRequest("An application may own only panels and projections.");
        }
    }

    private static boolean needsSubject(UpsertInput input) {
        return input.enforceUserAuthorization() || input.ownerAppId() != null
                || GovernedProductStorageService.sharedPublication(input.firstPublication());
    }

    private static void requireUpsert(UpsertInput input) {
        if (input == null) throw badRequest("A product is required.");
        requireBody(input.kind(), input.id(), input.ownerId(), input.status(), input.definition(), input.references());
        if (input.ownerAppId() != null) {
            if (input.ownerAppId().isBlank()) throw badRequest("ownerAppId cannot be blank.");
            if (input.kind() != Kind.PANEL && input.kind() != Kind.PROJECTION)
                throw badRequest("ownerAppId is only supported for PANEL and PROJECTION products.");
        }
        var revision = input.expectedRevision();
        if (revision == null ? input.kind() != Kind.OBJECT_DETAIL : revision < 0)
            throw badRequest("Expected revision is required except for object detail mappings.");
        var publication = input.firstPublication();
        if (publication != null && (input.kind() == Kind.OBJECT_DETAIL
                || publication.access() == null
                || !List.of("private", "domain", "policy").contains(publication.access())
                || ("policy".equals(publication.access()) ? blank(publication.policyId()) : publication.policyId() != null)))
            throw badRequest("Invalid first publication.");
    }

    private static void requireBody(Kind kind, String id, String owner, String status, JsonNode definition, List<Reference> refs) {
        requireTarget(kind, id);
        if ((owner != null && owner.isBlank()) || (status != null && (status.isBlank() || status.length() > 32))
                || definition == null || !definition.isObject() || refs == null)
            throw badRequest("An object definition and references array are required, and an owner ID cannot be blank.");
        for (var edge : refs) {
            if (edge == null || edge.targetKind() == null || blank(edge.targetId()) || blank(edge.usage()) || edge.usage().length() > 64)
                throw badRequest("Invalid product reference.");
        }
        if (kind == Kind.SKILL) {
            SkillPackageValidator.validate(definition);
        }
    }

    private static void requireTargets(List<Target> targets) {
        if (targets == null) throw badRequest("A targets array is required.");
        for (var target : targets) {
            if (target == null) throw badRequest("A product target is required.");
            requireTarget(target.kind(), target.id());
        }
    }

    private static void requireTarget(Kind kind, String id) {
        if (kind == null || blank(id)) throw badRequest("A product kind and ID are required.");
    }

    private static void requireDomain(String domain) {
        if (blank(domain) || domain.length() > 64) throw badRequest("A domain ID is required.");
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }
}
