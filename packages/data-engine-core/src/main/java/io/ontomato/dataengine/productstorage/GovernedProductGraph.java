package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.controller.ActionController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController.ProductGraphAuthorization;
import io.ontomato.dataengine.controller.OntologyModelPanelReads;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectVisibilityRange;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import jakarta.servlet.http.HttpServletRequest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class GovernedProductGraph {
    public record Panel(String id, String name, Integer revision, Boolean template, boolean builtin,
            List<Reference> references) {}
    public record Projection(String id, String name, Integer revision, boolean shared, boolean builtin,
            List<Reference> references) {}
    public record DetailMapping(String className, String panelId) {}

    public record Facts(List<Panel> panels, List<Projection> projections, List<DetailMapping> objectDetailMappings,
            List<JSONObject> applications, ProductGraphAuthorization authorization,
            Map<String, String> objectTypes, Map<String, String> interfaces,
            Map<String, String> actions, Map<String, String> metrics) {}

    private final GovernedProductStore store;
    private final BuiltinProductCatalog builtins;
    private final ApplicationCatalog applications;
    private final AuthorizationService authorization;
    private final AuthorizationPolicyGovernanceController grants;
    private final OntologyModelPanelReads model;
    private final ActionController actions;
    private final OntologyQueryService metrics;
    private final QueryAccessService queryAccess;
    private final AdminService admin;

    GovernedProductGraph(GovernedProductStore store, @Lazy BuiltinProductCatalog builtins, ApplicationCatalog applications,
            AuthorizationService authorization, AuthorizationPolicyGovernanceController grants, OntologyModelPanelReads model,
            ActionController actions, OntologyQueryService metrics, QueryAccessService queryAccess, AdminService admin) {
        this.store = store;
        this.builtins = builtins;
        this.applications = applications;
        this.authorization = authorization;
        this.grants = grants;
        this.model = model;
        this.actions = actions;
        this.metrics = metrics;
        this.queryAccess = queryAccess;
        this.admin = admin;
    }

    @Transactional(readOnly = true)
    public Facts read(SubjectContext subject, HttpServletRequest request) {
        var rows = store.graphRecords(subject.identity().domainId());
        var panelRange = range(subject, AuthorizationTypes.Kind.PANEL);
        var projectionRange = range(subject, AuthorizationTypes.Kind.PROJECTION);
        var panels = new ArrayList<Panel>();
        var projections = new ArrayList<Projection>();
        rows.stream().filter(row -> visible(row.record(), Kind.PANEL, panelRange)).forEach(row -> {
            var record = row.record();
            panels.add(new Panel(record.id(), record.name(), record.revision(), row.template(), false, record.references()));
        });
        builtins.list(Kind.PANEL).stream().filter(item -> panelRange.admits(item.id(), null))
                .forEach(item -> panels.add(new Panel(item.id(), item.name(), null, item.template(), true, item.references())));
        var panelIds = new LinkedHashSet<String>();
        panels.forEach(panel -> panelIds.add(panel.id()));
        var candidates = applications.productGraphCandidates(subject, panelIds);
        var grantFacts = grants.productGraphAuthorization(subject, candidates);
        var shared = grantFacts.domainSharedByKind().getOrDefault("PROJECTION", Set.of());
        rows.stream().map(GovernedProductStore.GraphRow::record)
                .filter(row -> visible(row, Kind.PROJECTION, projectionRange))
                .forEach(row -> projections.add(new Projection(row.id(), row.name(), row.revision(),
                        shared.contains(row.id()), false, row.references())));
        builtins.list(Kind.PROJECTION).stream().filter(item -> projectionRange.admits(item.id(), null))
                .forEach(item -> projections.add(new Projection(item.id(), item.name(), null, false, true, item.references())));

        var edges = new ArrayList<Reference>();
        panels.forEach(panel -> edges.addAll(panel.references()));
        projections.forEach(projection -> edges.addAll(projection.references()));
        var details = new ArrayList<DetailMapping>();
        for (var row : rows) {
            var record = row.record();
            if (record.kind() != Kind.OBJECT_DETAIL) continue;
            record.references().stream().filter(edge -> edge.targetKind() == TargetKind.PANEL
                    && panelIds.contains(edge.targetId())).forEach(edge -> {
                details.add(new DetailMapping(record.id(), edge.targetId()));
                edges.addAll(record.references());
            });
        }
        var interfaceIds = targets(edges, TargetKind.INTERFACE);
        return new Facts(panels, projections, details,
                candidates.stream().map(ApplicationCatalog.ProductGraphCandidate::references).toList(), grantFacts,
                model.productGraphLabels(subject, targets(edges, TargetKind.OBJECT_TYPE)),
                interfaceIds.isEmpty() ? Map.of() : model.productGraphInterfaceLabels(admin, subject, interfaceIds),
                labels(targets(edges, TargetKind.ACTION), id -> actions.productGraphLabel(subject, id)),
                metricLabels(targets(edges, TargetKind.METRIC), request));
    }

    private ObjectVisibilityRange range(SubjectContext subject, AuthorizationTypes.Kind kind) {
        return authorization.readObjectRanges(subject, kind, Set.of(AuthorizationTypes.Verb.USE))
                .get(AuthorizationTypes.Verb.USE);
    }

    private static boolean visible(StoredRecord row, Kind kind, ObjectVisibilityRange range) {
        return row.kind() == kind && range != null && range.admits(row.id(), row.ownerId(), row.effectiveCoauthorIds());
    }

    private static Set<String> targets(List<Reference> edges, TargetKind kind) {
        var ids = new LinkedHashSet<String>();
        edges.stream().filter(edge -> edge.targetKind() == kind).map(Reference::targetId).forEach(ids::add);
        return ids;
    }

    private Map<String, String> metricLabels(Set<String> ids, HttpServletRequest request) {
        if (ids.isEmpty()) return Map.of();
        QueryAccessService.Access access;
        try {
            access = queryAccess.access(request);
        } catch (ResponseStatusException refusal) {
            if (inaccessible(refusal)) return Map.of();
            throw refusal;
        }
        return labels(ids, id -> {
            try {
                return metrics.describeMetric(id, access).getString("name");
            } catch (ResponseStatusException refusal) {
                if (inaccessible(refusal)) return null;
                throw refusal;
            }
        });
    }

    private static boolean inaccessible(ResponseStatusException refusal) {
        return Set.of(401, 403, 404).contains(refusal.getStatusCode().value());
    }

    private static Map<String, String> labels(Set<String> ids, Function<String, String> read) {
        var labels = new LinkedHashMap<String, String>();
        for (var id : ids) {
            String name = read.apply(id);
            if (name != null) labels.put(id, name);
        }
        return labels;
    }
}
