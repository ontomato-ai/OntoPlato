package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.config.PlatformRefusalException;
import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.productstorage.GovernedProductOwnership;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

/**
 * Unified owner write service for updating direct coauthors on all 11 saveable object kinds.
 *
 * <p>Requires the kind's {@code *.save} operation and pre-mutation {@link Verb#EDIT} on the target
 * object; never requires {@code authorization.policies.change}, never alters the creator, and never
 * modifies frozen code/definitions.</p>
 */
@Service
public class ObjectCoauthorService {
    private static final Set<Kind> SUPPORTED_KINDS = Set.of(
            Kind.APPLICATION, Kind.PANEL, Kind.PROJECTION, Kind.COMPONENT, Kind.AGENT,
            Kind.METRIC, Kind.READ_FUNCTION, Kind.WRITE_FUNCTION,
            Kind.ACTION, Kind.WORKFLOW, Kind.TRIGGER);

    public record UpdateInput(Kind kind, String id, List<String> coauthorIds) {}
    public record UpdateResult(String kind, String id, List<String> coauthorIds,
                               ObjectPermissionService.AuthorRow authorRow) {}

    private final AuthorizationService authorization;
    private final DomainCoauthorValidator validator;
    private final ObjectPermissionService objectPermissions;
    private final GovernedProductOwnership productOwnership;
    private final MarketInstallationStore marketInstallations;
    private final ApplicationCatalog applications;
    private final ActionDao actions;
    private final MetricViewDao metrics;
    private final FunctionDao functions;
    private final WorkflowDao workflows;
    private final TaskStore triggers;

    public ObjectCoauthorService(
            AuthorizationService authorization,
            DomainCoauthorValidator validator,
            ObjectPermissionService objectPermissions,
            GovernedProductOwnership productOwnership,
            MarketInstallationStore marketInstallations,
            ApplicationCatalog applications,
            ActionDao actions,
            MetricViewDao metrics,
            FunctionDao functions,
            WorkflowDao workflows,
            TaskStore triggers) {
        this.authorization = authorization;
        this.validator = validator;
        this.objectPermissions = objectPermissions;
        this.productOwnership = productOwnership;
        this.marketInstallations = marketInstallations;
        this.applications = applications;
        this.actions = actions;
        this.metrics = metrics;
        this.functions = functions;
        this.workflows = workflows;
        this.triggers = triggers;
    }

    public static boolean supports(Kind kind) {
        return kind != null && SUPPORTED_KINDS.contains(kind);
    }

    @Transactional
    public UpdateResult update(SubjectContext ctx, UpdateInput input, GovernancePanelCopy copy) {
        if (input == null || !supports(input.kind()) || input.id() == null || input.id().isBlank()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A supported object kind and non-blank id are required.");
        }
        String domainId = ctx.identity().domainId();
        String id = input.id().trim();
        Kind kind = input.kind();

        return switch (kind) {
            case PANEL, PROJECTION, COMPONENT, AGENT -> updateProduct(ctx, domainId, kind, id, input.coauthorIds(), copy);
            case APPLICATION -> updateApplication(ctx, domainId, id, input.coauthorIds(), copy);
            case ACTION -> updateAction(ctx, domainId, id, input.coauthorIds(), copy);
            case METRIC -> updateMetric(ctx, domainId, id, input.coauthorIds(), copy);
            case READ_FUNCTION, WRITE_FUNCTION -> updateFunction(ctx, domainId, id, input.coauthorIds(), copy);
            case WORKFLOW -> updateWorkflow(ctx, domainId, id, input.coauthorIds(), copy);
            case TRIGGER -> updateTrigger(ctx, domainId, id, input.coauthorIds(), copy);
            default -> throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Unsupported object kind: " + kind);
        };
    }

    private UpdateResult updateProduct(SubjectContext ctx, String domainId, Kind kind, String id,
            List<String> requested, GovernancePanelCopy copy) {
        var product = productOwnership.find(domainId, kind, id)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Object not found."));
        if (product.builtin() || product.readOnly()) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Coauthors cannot be changed on a read-only object.");
        }
        var facts = new OwnerFacts(product.ownerId(), product.state(), product.effectiveCoauthorIds());
        requirePreMutationEdit(ctx, new ObjectTarget(domainId, kind, id), facts);
        List<String> normalized = validator.normalizeAndValidate(domainId, product.ownerId(), product.directCoauthorIds(), requested);
        productOwnership.updateCoauthors(domainId, kind, id, normalized);
        return new UpdateResult(kind.name(), id, normalized, objectPermissions.authorRowFor(ctx, kind, id, copy));
    }

    private UpdateResult updateApplication(SubjectContext ctx, String domainId, String id,
            List<String> requested, GovernancePanelCopy copy) {
        var subject = ctx.asJavaUser();
        var app = applications.find(id)
                .filter(candidate -> Objects.equals(domainId, candidate.getString("domainId")))
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Application not found."));
        if (marketInstallations.isManagedProduct(domainId, Kind.APPLICATION.name(), id)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Coauthors cannot be changed on a market-managed application.");
        }
        var facts = ApplicationCatalog.ownerFacts(app);
        requirePreMutationEdit(subject, new ObjectTarget(domainId, Kind.APPLICATION, id), facts);
        List<String> normalized = validator.normalizeAndValidate(domainId, facts.ownerId(), facts.coauthorIds(), requested);
        applications.updateCoauthors(id, domainId, normalized);
        return new UpdateResult(Kind.APPLICATION.name(), id, normalized,
                objectPermissions.authorRowFor(ctx, Kind.APPLICATION, id, copy));
    }

    private UpdateResult updateAction(SubjectContext ctx, String domainId, String id,
            List<String> requested, GovernancePanelCopy copy) {
        var subject = ctx.asJavaUser();
        actions.lock(id, domainId);
        var row = actions.queryById(id);
        var action = row != null && row.length > 0 && row[0] instanceof Action a && domainId.equals(a.getDomainId()) ? a : null;
        if (action == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Action not found.");
        if (Action.ORIGIN_SYSTEM.equals(action.getOrigin())) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Coauthors cannot be changed on a system action.");
        }
        var facts = ActionAuthorization.ownership(action);
        requirePreMutationEdit(subject, new ObjectTarget(domainId, Kind.ACTION, id), facts);
        List<String> normalized = validator.normalizeAndValidate(domainId, action.getCreatedBy(), action.getCoauthorIds(), requested);
        actions.updateCoauthors(id, domainId, normalized);
        return new UpdateResult(Kind.ACTION.name(), id, normalized,
                objectPermissions.authorRowFor(ctx, Kind.ACTION, id, copy));
    }

    private UpdateResult updateMetric(SubjectContext ctx, String domainId, String id,
            List<String> requested, GovernancePanelCopy copy) {
        var subject = ctx.asJavaUser();
        metrics.lock(id, domainId);
        var row = metrics.queryById(id, domainId);
        var metric = row != null && row.length > 0 && row[0] instanceof MetricView m ? m : null;
        if (metric == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Metric not found.");
        if (MetricView.ORIGIN_SYSTEM.equals(metric.getOrigin())) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Coauthors cannot be changed on a system metric.");
        }
        var access = CapabilityDefinitions.access(metric, Verb.EDIT);
        requirePreMutationEdit(subject, access.target(), access.ownerFacts());
        List<String> normalized = validator.normalizeAndValidate(domainId, metric.getCreatedBy(), metric.getCoauthorIds(), requested);
        metrics.updateCoauthors(id, domainId, normalized);
        return new UpdateResult(Kind.METRIC.name(), id, normalized,
                objectPermissions.authorRowFor(ctx, Kind.METRIC, id, copy));
    }

    private UpdateResult updateFunction(SubjectContext ctx, String domainId, String id,
            List<String> requested, GovernancePanelCopy copy) {
        var subject = ctx.asJavaUser();
        functions.lock(id);
        var fn = functions.queryById(id);
        if (fn == null || !domainId.equals(fn.getDomainId())) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Function not found.");
        }
        if (Function.ORIGIN_SYSTEM.equals(fn.getOrigin())
                || Function.OPERATION_PRODUCT.equals(fn.getOperation())
                || fn.getSourceArtifact() != null) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Coauthors cannot be changed on a read-only function.");
        }
        var access = CapabilityDefinitions.access(fn, Verb.EDIT);
        Kind actualKind = access.target().kind();
        requirePreMutationEdit(subject, access.target(), access.ownerFacts());
        List<String> normalized = validator.normalizeAndValidate(domainId, fn.getCreatedBy(), fn.getCoauthorIds(), requested);
        functions.updateCoauthors(id, domainId, normalized);
        return new UpdateResult(actualKind.name(), id, normalized,
                objectPermissions.authorRowFor(ctx, actualKind, id, copy));
    }

    private UpdateResult updateWorkflow(SubjectContext ctx, String domainId, String id,
            List<String> requested, GovernancePanelCopy copy) {
        var subject = ctx.asJavaUser();
        Workflow wf = workflows.queryByIdForUpdate(id, domainId);
        if (wf == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Workflow not found.");
        var access = CapabilityDefinitions.access(wf, Verb.EDIT);
        requirePreMutationEdit(subject, access.target(), access.ownerFacts());
        List<String> normalized = validator.normalizeAndValidate(domainId, wf.getCreatedBy(), wf.getCoauthorIds(), requested);
        workflows.updateCoauthors(id, domainId, normalized);
        return new UpdateResult(Kind.WORKFLOW.name(), id, normalized,
                objectPermissions.authorRowFor(ctx, Kind.WORKFLOW, id, copy));
    }

    private UpdateResult updateTrigger(SubjectContext ctx, String domainId, String id,
            List<String> requested, GovernancePanelCopy copy) {
        var subject = ctx.asJavaUser();
        Trigger trigger = triggers.get(id, true);
        if (trigger == null || !domainId.equals(trigger.domain())) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Trigger not found.");
        }
        var access = CapabilityDefinitions.access(trigger, Verb.EDIT);
        requirePreMutationEdit(subject, access.target(), access.ownerFacts());
        List<String> normalized = validator.normalizeAndValidate(domainId, trigger.creator(), trigger.coauthors(), requested);
        triggers.updateCoauthors(id, domainId, normalized);
        return new UpdateResult(Kind.TRIGGER.name(), id, normalized,
                objectPermissions.authorRowFor(ctx, Kind.TRIGGER, id, copy));
    }

    private void requirePreMutationEdit(SubjectContext subject, ObjectTarget target, OwnerFacts facts) {
        var stored = authorization.storedOwnerFacts(target);
        if (facts.personal() || stored != null && stored.personal())
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Object not found.");
        var save = authorization.decide(subject, ObjectSave.request(target.kind()));
        if (!save.allowed()) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, save.code(), save.reason(), save.params());
        }
        var edit = authorization.decide(subject, new ObjectAccess(target, Verb.EDIT, facts));
        if (!edit.allowed()) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, edit.code(), edit.reason(), edit.params());
        }
    }
}
