package io.ontomato.dataengine.controller;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.applications.ApplicationShareLinks;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Selection;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import jakarta.servlet.http.HttpServletRequest;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;
import org.springframework.context.annotation.Bean;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
public final class ObjectAuthorizationController {
    public static final String DECIDE_BATCH = "/authorization/objects/decide-batch";
    public static final String READ_RANGES = "/authorization/objects/read-ranges";
    private static final Set<Kind> CATALOGUE_KINDS = Set.of(Kind.PANEL, Kind.PROJECTION, Kind.COMPONENT, Kind.AGENT);
    public static final String FIRST_PUBLICATION = "/authorization/objects/first-publication";
    public static final String FIRST_PUBLICATION_OPTIONS = "/authorization/objects/first-publication-options";
    public static final String SKILL_EDITOR_ACCESS = "/authorization/objects/skill-editor-access";
    public static final String RETIRE = "/authorization/objects/retire";
    public static final String VOCABULARY = "/authorization/objects/vocabulary";
    public static final String SUMMARIES = "/authorization/objects/summaries";
    public static final String DETAIL = "/authorization/objects/detail";
    public static final String CHANGE = "/authorization/objects/change";

    public record DecisionInput(ObjectTarget target, Verb verb, OwnerFacts ownerFacts, Kind save) {}
    public record BatchInput(List<DecisionInput> requests) {}
    public record BatchResult(List<Decision> decisions) {}
    public record RangesInput(Kind kind, Set<Verb> verbs) {}
    public record RangesResult(Map<Verb, ObjectVisibilityRange> ranges) {}
    public record PublicationInput(ObjectTarget target, OwnerFacts ownerFacts, Selection access) {}
    public record PublicationResult(boolean granted) {}
    public record RetireInput(ObjectTarget target, OwnerFacts ownerFacts) {}
    private record ProductRecordInput(ObjectTarget target, OwnerFacts ownerFacts, boolean details) {}
    public record SkillEditorAccessInput(String agentTarget, ObjectTarget target, OwnerFacts ownerFacts) {}
    public record SummariesInput(List<ObjectPermissionService.SummaryTargetInput> items) {}
    public record SummariesResult(List<ObjectPermissionService.ObjectPermissionSummary> items) {}

    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final AuthorizationService authorization;
    private final AuthorizationPolicies policies;
    private final ObjectPermissionService objectPermissions;
    private final ApplicationShareLinks shares;

    public ObjectAuthorizationController(WorkbenchServiceAuthentication workbench, SaTokenIdentityService identity,
            AuthorizationService authorization, AuthorizationPolicies policies,
            ObjectPermissionService objectPermissions, ApplicationShareLinks shares) {
        this.workbench = workbench;
        this.identity = identity;
        this.authorization = authorization;
        this.policies = policies;
        this.objectPermissions = objectPermissions;
        this.shares = shares;
    }

    @PostMapping(DECIDE_BATCH)
    public BatchResult decideBatch(HttpServletRequest request, @RequestBody BatchInput input) {
        var share = request.getHeader(ApplicationShareLinks.HEADER) == null ? null : shares.resolve(request);
        var actor = share == null ? actor(request) : share.subject().identity();
        if (input.requests() == null) throw badRequest("A requests array is required.");
        var operations = input.requests().stream().map(item -> operation(actor, item)).toList();
        var subject = share == null ? authorization.resolveSubject(actor) : share.subject();
        return new BatchResult(authorization.decideBatch(subject, operations));
    }

    @Owned
    @PostMapping(READ_RANGES)
    public RangesResult readRanges(HttpServletRequest request, @RequestBody RangesInput input) {
        var actor = actor(request);
        if (input.kind() == null || !CATALOGUE_KINDS.contains(input.kind()) || input.verbs() == null || input.verbs().isEmpty())
            throw badRequest("A catalogue object kind and its access verbs are required.");
        input.verbs().forEach(verb -> AuthorizationPolicies.requireObjectReadVerb(input.kind(), verb));
        return new RangesResult(authorization.readObjectRanges(authorization.resolveSubject(actor), input.kind(), input.verbs()));
    }

    @PostMapping(FIRST_PUBLICATION_OPTIONS)
    public AuthorizationPolicies.FirstPublicationOptions firstPublicationOptions(HttpServletRequest request) {
        var actor = actor(request);
        return policies.firstPublicationOptions(authorization.resolveSubject(actor), copy(request));
    }

    @PostMapping(FIRST_PUBLICATION)
    public PublicationResult firstPublication(HttpServletRequest request, @RequestBody PublicationInput input) {
        var actor = actor(request);
        requireFacts(actor, input.target(), input.ownerFacts());
        var access = input.access() == null ? Selection.SELF : input.access();
        return new PublicationResult(policies.firstPublication(authorization.resolveSubject(actor),
                input.target(), input.ownerFacts(), access));
    }

    @PostMapping(VOCABULARY)
    public ObjectPermissionVocabulary.VocabularyView vocabulary(HttpServletRequest request) {
        actor(request);
        return objectPermissions.vocabulary(copy(request));
    }

    @PostMapping(SUMMARIES)
    public SummariesResult summaries(HttpServletRequest request, @RequestBody SummariesInput input) {
        var actor = actor(request);
        if (input == null || input.items() == null) throw badRequest("An items array is required.");
        return new SummariesResult(objectPermissions.summaries(
                authorization.resolveSubject(actor), input.items(), copy(request)));
    }

    @PostMapping(DETAIL)
    public ObjectPermissionService.ObjectPermissionDetail detail(HttpServletRequest request,
            @RequestBody ObjectPermissionService.DetailTargetInput input) {
        var actor = actor(request);
        if (input == null) throw badRequest("An object target is required.");
        return objectPermissions.detail(authorization.resolveSubject(actor), input, copy(request));
    }

    @PostMapping(CHANGE)
    public ObjectPermissionService.ChangeResult change(HttpServletRequest request,
            @RequestBody ObjectPermissionService.ChangeInput input) {
        var actor = actor(request);
        return objectPermissions.change(authorization.resolveSubject(actor), input, copy(request));
    }

    @Bean
    WorkbenchPanelRead objectPermissionDetailRead(ObjectMapper json) {
        return new WorkbenchPanelRead("platform:PermissionPolicy", "objectPermissions", (subject, parameters) -> {
            var input = json.convertValue(parameters, ObjectPermissionService.DetailTargetInput.class);
            var locale = LocaleContextHolder.getLocale().toLanguageTag();
            return objectPermissions.detail(subject, input, GovernancePanelCopy.of(locale));
        });
    }

    @Bean
    WorkbenchPanelRead objectPermissionSummariesRead(ObjectMapper json) {
        return new WorkbenchPanelRead("platform:PermissionPolicy", "objectPermissionSummaries", (subject, parameters) -> {
            var input = json.convertValue(parameters, SummariesInput.class);
            var locale = LocaleContextHolder.getLocale().toLanguageTag();
            return new SummariesResult(objectPermissions.summaries(subject, input.items(), GovernancePanelCopy.of(locale)));
        });
    }

    /**
     * Fact behind platform:Skill/editorAccess: a draft requires AGENT CREATE, while an existing agent target requires
     * EDIT on that agent. The caller supplies the agent object's current owner facts because assistant agent rows are
     * owned by the workbench store, not by this service.
     */
    @PostMapping(SKILL_EDITOR_ACCESS)
    public Decision skillEditorAccess(HttpServletRequest request, @RequestBody SkillEditorAccessInput input) {
        var actor = actor(request);
        return skillEditorAccess(input, actor, () -> authorization.resolveSubject(actor));
    }

    @Bean
    WorkbenchPanelRead skillEditorAccessRead(ObjectMapper json) {
        return new WorkbenchPanelRead("platform:Skill", "editorAccess", (subject, parameters) ->
            skillEditorAccess(json.convertValue(parameters, SkillEditorAccessInput.class), subject.identity(), () -> subject));
    }

    private Decision skillEditorAccess(SkillEditorAccessInput input, VerifiedIdentity actor, Supplier<SubjectContext> subject) {
        if (input == null || blank(input.agentTarget())) throw badRequest("An agentTarget is required.");
        Request operation;
        if ("draft".equals(input.agentTarget())) {
            if (input.target() != null || input.ownerFacts() != null)
                throw badRequest("A draft skill editor access check cannot include an object target or owner facts.");
            operation = io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.AGENT);
        } else {
            if (input.target() == null || input.target().kind() != Kind.AGENT || !input.agentTarget().equals(input.target().id()))
                throw badRequest("An existing agentTarget must identify the same AGENT object target.");
            requireFacts(actor, input.target(), input.ownerFacts());
            operation = new ObjectAccess(input.target(), Verb.EDIT, input.ownerFacts());
        }
        return authorization.decide(subject.get(), operation);
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    @ResponseStatus(HttpStatus.BAD_REQUEST)
    public void malformedBody() {}

    @PostMapping(RETIRE)
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void retire(HttpServletRequest request, @RequestBody RetireInput input) {
        var actor = actor(request);
        requireFacts(actor, input.target(), input.ownerFacts());
        policies.retireObject(authorization.resolveSubject(actor), input.target(), input.ownerFacts());
    }

    @Bean
    WorkbenchPanelRead productPanelRecord(ObjectMapper json, MemberPrincipalDirectory principals) {
        return productRecord("platform:ProductPanel", Kind.PANEL, json, principals);
    }

    @Bean
    WorkbenchPanelRead productProjectionRecord(ObjectMapper json, MemberPrincipalDirectory principals) {
        return productRecord("platform:ProductProjection", Kind.PROJECTION, json, principals);
    }

    private WorkbenchPanelRead productRecord(String type, Kind kind, ObjectMapper json,
            MemberPrincipalDirectory principals) {
        return new WorkbenchPanelRead(type, "record", (subject, parameters) -> {
            var input = json.convertValue(parameters, ProductRecordInput.class);
            var target = input.target();
            var facts = input.ownerFacts();
            requireFacts(subject.identity(), target, facts);
            if (target.kind() != kind) throw badRequest("Mismatched product kind.");
            var access = policies.productRecordAccess(subject, target, facts, input.details());
            var result = new LinkedHashMap<String, Object>();
            var copy = GovernancePanelCopy.of(org.springframework.context.i18n.LocaleContextHolder.getLocale().toLanguageTag());
            result.put("editable", access.editable());
            result.put("levelLabel", ObjectPermissionVocabulary.verbLabel(access.editable() ? Verb.EDIT : Verb.USE, copy));
            result.put("canViewPermissions", access.editable() || policies.canReadPolicies(subject));
            if (access.shared() != null) result.put("shared", access.shared());
            if (input.details() && facts.ownerId() != null) {
                var label = principals.principalNames(target.domainId(), List.of(facts.ownerId())).get(facts.ownerId());
                if (label != null) result.put("ownerLabel", label);
            }
            return result;
        });
    }

    private VerifiedIdentity actor(HttpServletRequest request) {
        workbench.authenticate(request);
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null)
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Normal user authentication is required.");
        var user = identity.getCurrentUser();
        if (user == null || !user.isEnable() || blank(user.getId()) || blank(user.getDomainId()))
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "An active user in a domain is required.");
        return new VerifiedIdentity(user.getDomainId(), identity.workbenchSubjectId(user), QueryGrantService.limit(request), identity.interactiveLogin(request, user));
    }

    private static GovernancePanelCopy copy(HttpServletRequest request) {
        return GovernancePanelCopy.of(request.getHeader(ControllerConst.LANG_HEADER_KEY));
    }

    private static Request operation(VerifiedIdentity actor, DecisionInput item) {
        if (item == null) throw badRequest("An object operation is required.");
        if (item.save() != null) {
            if (item.target() != null || item.verb() != null || item.ownerFacts() != null
                    || item.save() == Kind.ENTRY || item.save() == Kind.SKILL)
                throw badRequest("A save request needs a grantable object kind without target or verb.");
            return io.ontomato.dataengine.service.authorization.ObjectSave.request(item.save());
        }
        requireFacts(actor, item.target(), item.ownerFacts());
        AuthorizationPolicies.requireObjectDecision(item.target().kind(), item.target().id(), item.verb());
        return new ObjectAccess(item.target(), item.verb(), item.ownerFacts());
    }

    private static void requireFacts(VerifiedIdentity actor, ObjectTarget target, OwnerFacts facts) {
        if (target == null || blank(target.domainId()) || target.kind() == null || blank(target.id()) || facts == null)
            throw badRequest("An object target with its domain and owner facts is required.");
        if (!actor.domainId().equals(target.domainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The object must be in your domain.");
        if ((facts.ownerId() != null && facts.ownerId().isBlank()) || facts.coauthorIds().stream().anyMatch(String::isBlank)
                || (facts.state() == DefinitionState.DRAFT && facts.ownerId() == null && facts.coauthorIds().isEmpty()))
            throw badRequest("Invalid object owner facts.");
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }

    private static ResponseStatusException badRequest(String reason) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, reason);
    }
}
