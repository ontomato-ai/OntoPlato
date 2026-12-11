package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalog.PanelUseLocation;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.context.annotation.Lazy;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

@Service
public class GovernedProductStorageService {
    private static final String BUILTIN_PREFIX = "builtin-product-";
    private static final String OBJECT_DETAILS_CHANGE = "object-details.mapping.change";

    private final GovernedProductStore store;
    private final TransactionTemplate transactions;
    private final BuiltinProductCatalog builtins;
    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final ApplicationCatalog applications;
    private final AuditLogDao audit;

    GovernedProductStorageService(GovernedProductStore store, TransactionTemplate transactions,
            @Lazy BuiltinProductCatalog builtins, AuthorizationService authorization, AuthorizationPolicies policies,
            ApplicationCatalog applications, AuditLogDao audit) {
        this.store = store;
        this.transactions = transactions;
        this.builtins = builtins;
        this.authorization = authorization;
        this.policies = policies;
        this.applications = applications;
        this.audit = audit;
    }

    public boolean registered(String domain, Kind kind, String id) {
        return builtins.exists(kind, id) || store.exists(new Key(domain, kind, id));
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public GetResult get(GetInput input) {
        var known = input.knownRevisions();
        if (known == null || known.isEmpty())
            return new GetResult(store.byIds(input.domainId(), input.kind(), input.ids(), true, input.includeReferences()), List.of());
        var changed = new ArrayList<String>();
        var unchanged = new ArrayList<String>();
        for (var row : store.byIds(input.domainId(), input.kind(), input.ids(), false, false)) {
            var version = known.get(row.id());
            (version != null && version.matches(row) ? unchanged : changed).add(row.id());
        }
        return new GetResult(store.byIds(input.domainId(), input.kind(), changed, true, input.includeReferences()), unchanged);
    }

    public Items revisions(RevisionsInput input) {
        return new Items(store.revisions(input.domainId(), input.targets()));
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public ListResult list(ListInput input) {
        return store.list(input);
    }

    public UpsertResult upsert(UpsertInput input, SubjectContext subject) {
        return transactions.execute(tx -> {
            store.lockDomain(input.domainId());
            return write(input.domainId(), input, input.enforceUserAuthorization(), subject);
        });
    }

    public BatchResult batchUpsert(BatchInput input, SubjectContext subject) {
        return transactions.execute(tx -> {
            store.lockDomain(input.domainId());
            return new BatchResult(input.items().stream().map(item -> write(input.domainId(), item,
                    input.enforceUserAuthorization() || item.enforceUserAuthorization(), subject).record()).toList());
        });
    }

    private UpsertResult write(String domain, UpsertInput input, boolean enforce, SubjectContext subject) {
        var key = new Key(domain, input.kind(), input.id());
        requireCustomId(key);
        var existing = store.find(key, false, false);
        var revision = input.expectedRevision();
        if (revision != null && revision > 0 && (existing == null || existing.revision() != revision))
            throw revisionConflict(key);
        if (revision != null && revision == 0 && existing != null)
            throw idConflict(key);
        boolean created = existing == null;
        if (created && key.kind().sharedIdSpace() && store.sharedIdTaken(key))
            throw idConflict(key);

        if (enforce) {
            if (key.kind() == Kind.OBJECT_DETAIL) {
                requireAllowed(authorization.decide(subject, new AuthorizationService.Management(OBJECT_DETAILS_CHANGE)));
            } else if (created) {
                requireAllowed(authorization.decide(subject, new AuthorizationService.Create(authorizationKind(key.kind()))));
            } else {
                requireAllowed(edit(subject, existing));
            }
        }
        String owner = created || key.kind() == Kind.OBJECT_DETAIL ? input.ownerId() : existing.ownerId();
        if (enforce && (created || key.kind() == Kind.OBJECT_DETAIL) && !subject.identity().userId().equals(owner))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The product owner must be the acting user.");

        String name = input.name() == null ? "" : input.name();
        String status = input.status() == null ? "ACTIVE" : input.status();
        if (created) {
            store.insert(key, owner, name, status, 1, input.definition().toString(), null, null, false);
            if (sharedPublication(input.firstPublication())) {
                policies.firstPublication(subject, authorizationTarget(key),
                        new AuthorizationTypes.OwnerFacts(owner, AuthorizationTypes.DefinitionState.DRAFT),
                        new AuthorizationPolicies.Selection(
                                AuthorizationPolicies.Audience.valueOf(input.firstPublication().access()),
                                input.firstPublication().policyId()));
            }
        } else {
            store.update(key, owner, name, status, input.definition().toString());
        }
        store.replaceReferences(key, input.references());
        audit(key, subject, created ? AuditLog.OPERATION_ADD : AuditLog.OPERATION_UPD);
        return new UpsertResult(store.find(key, true, true), created);
    }

    public DeleteResult delete(DeleteInput input, SubjectContext subject) {
        return transactions.execute(tx -> {
            var key = new Key(input.domainId(), input.kind(), input.id());
            store.lockDomain(key.domainId());
            requireCustomId(key);
            var row = store.find(key, false, input.cascadeExclusiveProjections() && key.kind() == Kind.PANEL);
            if (row == null)
                throw new Conflict(HttpStatus.NOT_FOUND, "OBJECT_NOT_FOUND", "Product does not exist: " + key.id(), null);
            if (input.expectedRevision() != null && row.revision() != input.expectedRevision())
                throw revisionConflict(key);

            var editor = input.enforceUserAuthorization() ? subject : null;
            if (editor != null) {
                var decision = key.kind() == Kind.OBJECT_DETAIL
                        ? authorization.decide(editor, new AuthorizationService.Management(OBJECT_DETAILS_CHANGE))
                        : edit(editor, row);
                requireAllowed(decision);
            }

            if (key.kind() != Kind.OBJECT_DETAIL) {
                var target = new UsedByInput(key.domainId(), TargetKind.valueOf(key.kind().name()), key.id(), false);
                var ignored = input.ignoreReferrers() == null ? List.<Target>of() : input.ignoreReferrers();
                var inbound = store.referring(target).stream().filter(source -> !source.key().equals(key)
                        && !ignored.contains(new Target(source.kind(), source.id()))).toList();
                var fixed = builtins.findReferencing(target.targetKind(), target.targetId());
                var uses = usedBy(target, inbound, fixed);
                if (!inbound.isEmpty() || !fixed.isEmpty() || !uses.applications().isEmpty() || !uses.frames().isEmpty())
                    throw new Conflict(HttpStatus.CONFLICT, "OBJECT_IN_USE", "Product is in use: " + key.id(), uses);
            }

            var deleted = new ArrayList<Deleted>();
            if (key.kind() == Kind.PANEL && input.cascadeExclusiveProjections()) {
                row.references().stream().filter(edge -> edge.targetKind() == TargetKind.PROJECTION)
                        .map(Reference::targetId).distinct()
                        .forEach(id -> cascadeProjection(row.key(), id, editor, deleted));
            }
            remove(row, editor, deleted);
            return new DeleteResult(deleted);
        });
    }

    private void cascadeProjection(Key panel, String id, SubjectContext subject, List<Deleted> deleted) {
        var projection = store.find(new Key(panel.domainId(), Kind.PROJECTION, id), false, false);
        if (projection == null || (subject != null && !edit(subject, projection).allowed())) return;

        var target = new UsedByInput(panel.domainId(), TargetKind.PROJECTION, id, false);
        boolean exclusive = store.referring(target).stream().allMatch(source -> source.key().equals(panel));
        if (exclusive && builtins.findReferencing(TargetKind.PROJECTION, id).isEmpty())
            remove(projection, subject, deleted);
    }

    private void remove(StoredRecord row, SubjectContext subject, List<Deleted> deleted) {
        if (row.kind() != Kind.OBJECT_DETAIL) policies.retireObject(authorizationTarget(row.key()));
        store.delete(row.key());
        audit(row.key(), subject, AuditLog.OPERATION_DEL);
        deleted.add(new Deleted(row.kind(), row.id(), row.revision()));
    }

    public UsedBy usedBy(UsedByInput input) {
        return usedBy(input, store.referring(input), builtins.findReferencing(input.targetKind(), input.targetId()));
    }

    private UsedBy usedBy(UsedByInput input, List<StoredRecord> rows, List<BuiltinProductCatalog.Item> fixed) {
        var apps = new ArrayList<ApplicationUse>();
        var frames = new ArrayList<FrameUse>();
        if (input.targetKind() == TargetKind.PANEL) {
            var uses = input.allDomains()
                    ? applications.panelUsesByPanel(null, input.targetId(), true)
                    : applications.panelUsesByPanel(input.domainId(), input.targetId());
            uses.entries().stream().collect(Collectors.groupingBy(PanelUseLocation::applicationId,
                    LinkedHashMap::new, Collectors.toList())).values()
                    .forEach(entries -> apps.add(new ApplicationUse(entries.getFirst().applicationId(),
                            entries.getFirst().names(), entries.stream().map(PanelUseLocation::useId).distinct().toList())));
            uses.frames().forEach(frame -> frames.add(new FrameUse(frame.applicationId(), frame.names())));
        }
        var panels = new ArrayList<ProductUse>();
        var projections = new ArrayList<ProductUse>();
        var details = new ArrayList<ObjectDetailUse>();
        var components = new ArrayList<ComponentUse>();
        var agents = new ArrayList<AgentUse>();
        for (var row : rows) {
            switch (row.kind()) {
                case PANEL -> panels.add(new ProductUse(row.domainId(), row.id(), row.name(), false));
                case PROJECTION -> projections.add(new ProductUse(row.domainId(), row.id(), row.name(), false));
                case OBJECT_DETAIL -> details.add(new ObjectDetailUse(row.domainId(), row.id()));
                case COMPONENT -> components.add(new ComponentUse(row.domainId(), row.id(), row.name()));
                case AGENT -> agents.add(new AgentUse(row.domainId(), row.id(), row.name()));
                case SKILL -> { }
            }
        }
        for (var item : fixed) {
            if (item.kind() == Kind.PANEL) panels.add(new ProductUse(null, item.id(), item.name(), true));
            if (item.kind() == Kind.PROJECTION) projections.add(new ProductUse(null, item.id(), item.name(), true));
        }
        return new UsedBy(apps, frames, panels, projections, details, components, agents);
    }

    public MigrationResult migrate(MigrationInput input) {
        return transactions.execute(tx -> {
            var domains = input.items().stream().map(MigrationItem::domainId).distinct().sorted().toList();
            if (domains.isEmpty()) return new MigrationResult(0, 0, List.of());
            var existing = store.existingDomains(domains);
            domains.stream().filter(existing::contains).forEach(store::lockDomain);
            int inserted = 0;
            int skipped = 0;
            var missing = new ArrayList<Key>();
            for (var item : input.items()) {
                var key = new Key(item.domainId(), item.kind(), item.id());
                if (!existing.contains(key.domainId())) {
                    missing.add(key);
                    continue;
                }
                requireCustomId(key);
                if (key.kind().sharedIdSpace() && store.sharedIdTaken(key) && !store.exists(key))
                    throw idConflict(key);
                int count = store.insert(key, item.ownerId(), item.name(), item.status() == null ? "ACTIVE" : item.status(), item.revision(),
                        item.definition().toString(), item.createdAt(), item.updatedAt(), true);
                if (count == 1) {
                    store.insertReferences(key, item.references());
                    inserted++;
                } else {
                    skipped++;
                }
            }
            return new MigrationResult(inserted, skipped, missing);
        });
    }

    static boolean sharedPublication(FirstPublication publication) {
        return publication != null && !"private".equals(publication.access());
    }

    private static void requireCustomId(Key key) {
        if (key.kind().sharedIdSpace() && key.id().startsWith(BUILTIN_PREFIX)) throw idConflict(key);
    }

    private static Conflict idConflict(Key key) {
        return new Conflict(HttpStatus.CONFLICT, "ID_CONFLICT", "Product ID is reserved or already in use: " + key.id(), null);
    }

    private static Conflict revisionConflict(Key key) {
        return new Conflict(HttpStatus.CONFLICT, "REVISION_CONFLICT", "Product revision has changed: " + key.id(), null);
    }

    private AuthorizationService.Decision edit(SubjectContext subject, StoredRecord row) {
        return authorization.decide(subject, new AuthorizationService.ObjectAccess(authorizationTarget(row.key()),
                AuthorizationTypes.Verb.EDIT,
                new AuthorizationTypes.OwnerFacts(row.ownerId(), AuthorizationTypes.DefinitionState.PUBLISHED)));
    }

    private static AuthorizationTypes.Kind authorizationKind(Kind kind) {
        return AuthorizationTypes.Kind.valueOf(kind.name());
    }

    private static AuthorizationTypes.ObjectTarget authorizationTarget(Key key) {
        return new AuthorizationTypes.ObjectTarget(key.domainId(), authorizationKind(key.kind()), key.id());
    }

    private static void requireAllowed(AuthorizationService.Decision decision) {
        if (!decision.allowed()) throw new ResponseStatusException(HttpStatus.FORBIDDEN, decision.reason());
    }

    private void audit(Key key, SubjectContext subject, String operation) {
        var event = new AuditLog();
        event.setId(UUID.randomUUID().toString());
        event.setBussiness(key.kind().name());
        event.setByAi(false);
        event.setUserId(subject == null ? "workbench" : subject.identity().userId());
        event.setOperation(operation);
        event.setDescription(key.id());
        event.setOperateTime(System.currentTimeMillis());
        audit.save(event, key.domainId());
    }

    static final class Conflict extends RuntimeException {
        final HttpStatus status;
        final String code;
        final UsedBy usedBy;

        Conflict(HttpStatus status, String code, String message, UsedBy usedBy) {
            super(message);
            this.status = status;
            this.code = code;
            this.usedBy = usedBy;
        }

        Map<String, Object> body() {
            return usedBy == null ? Map.of("code", code, "message", getMessage())
                    : Map.of("code", code, "message", getMessage(), "usedBy", usedBy);
        }
    }
}
