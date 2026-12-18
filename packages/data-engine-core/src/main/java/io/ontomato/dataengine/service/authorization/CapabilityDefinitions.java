package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/**
 * The capability definitions' authorization entry: functions, metrics, triggers and workflows record Java users as
 * their authors, so every decision here judges the person by the Java user ID.
 */
@Service
public class CapabilityDefinitions {
    private final AuthorizationService authorization;
    private final SaTokenIdentityService identity;

    public CapabilityDefinitions(AuthorizationService authorization, SaTokenIdentityService identity) {
        this.authorization = authorization;
        this.identity = identity;
    }

    public SubjectContext current() {
        return subject(identity.getCurrentUser());
    }

    public SubjectContext subject(User user) {
        return subject(user, CredentialLimit.UNRESTRICTED);
    }

    public SubjectContext subject(User user, CredentialLimit limit) {
        return authorization.resolveSubject(new VerifiedIdentity(user.getDomainId(), user.getId(), limit));
    }

    public boolean canRead(SubjectContext subject, ObjectAccess use) {
        return readDecision(subject, use).allowed();
    }

    public boolean canReadStored(SubjectContext subject, MetricView metric) {
        return authorization.decideStoredDefinitionRead(subject.asJavaUser(), access(metric, Verb.VIEW)).allowed();
    }

    public boolean canReadStored(SubjectContext subject, Function function) {
        String operation = function.getOperation();
        return (Function.OPERATION_READ.equals(operation) || Function.OPERATION_WRITE.equals(operation))
                && authorization.decideStoredDefinitionRead(subject.asJavaUser(), access(function, Verb.VIEW)).allowed();
    }

    public void requireRead(SubjectContext subject, ObjectAccess use) {
        var decision = readDecision(subject, use);
        if (!decision.allowed()) throw new Denied(decision);
    }

    private Decision readDecision(SubjectContext subject, ObjectAccess use) {
        return decide(subject, new ObjectAccess(use.target(), Verb.VIEW, use.ownerFacts()));
    }

    public boolean allows(SubjectContext subject, Request request) {
        return decide(subject, request).allowed();
    }

    public void require(SubjectContext subject, Request request) {
        var decision = decide(subject, request);
        if (!decision.allowed()) throw new Denied(decision);
    }

    public void requireSave(SubjectContext subject, Kind kind, ObjectAccess existing) {
        require(subject, ObjectSave.request(kind));
        if (existing != null) require(subject, existing);
    }

    public Decision decide(SubjectContext subject, Request request) {
        return authorization.decide(subject.asJavaUser(), request);
    }

    public static ObjectAccess access(MetricView metric, Verb verb) {
        var access = access(metric.getDomainId(), Kind.METRIC, metric.getId(), metric.getCreatedBy(),
                metric.getCoauthorIds(), metric.getStatus(), MetricView.STATUS_PENDING_REVIEW, verb);
        var facts = access.ownerFacts();
        return new ObjectAccess(access.target(), verb,
                new OwnerFacts(facts.ownerId(), facts.state(), facts.coauthorIds(), metric.isPersonal()));
    }

    public static Kind functionKind(String operation) {
        return Function.OPERATION_WRITE.equals(operation) ? Kind.WRITE_FUNCTION : Kind.READ_FUNCTION;
    }

    public static ObjectAccess access(Function function, Verb verb) {
        return new ObjectAccess(new ObjectTarget(function.getDomainId(), functionKind(function.getOperation()), function.getId()),
                verb, new OwnerFacts(author(function.getCreatedBy()),
                        function.isPublished() ? DefinitionState.PUBLISHED : DefinitionState.DRAFT,
                        function.getCoauthorIds(), function.isPersonal()));
    }

    public static ObjectAccess access(Trigger trigger, Verb verb) {
        return triggerAccess(trigger.domain(), trigger.id(), trigger.creator(), trigger.status(), trigger.coauthors(), verb);
    }

    public static ObjectAccess triggerAccess(String domain, String id, String creator, String status,
            List<String> coauthors, Verb verb) {
        var state = Trigger.PENDING_REVIEW.equals(status) ? DefinitionState.DRAFT : DefinitionState.PUBLISHED;
        return new ObjectAccess(new ObjectTarget(domain, Kind.TRIGGER, id), verb, new OwnerFacts(creator, state, coauthors));
    }

    public static ObjectAccess access(Workflow workflow, Verb verb) {
        var state = Workflow.STATUS_DRAFT.equals(workflow.getStatus()) ? DefinitionState.DRAFT : DefinitionState.PUBLISHED;
        return new ObjectAccess(new ObjectTarget(workflow.getDomainId(), Kind.WORKFLOW, workflow.getId()), verb,
                new OwnerFacts(author(workflow.getCreatedBy()), state, workflow.getCoauthorIds()));
    }

    private static ObjectAccess access(String domainId, Kind kind, String id, String owner, List<String> coauthors,
                                       String status, String draftStatus, Verb verb) {
        return new ObjectAccess(new ObjectTarget(domainId, kind, id), verb,
                new OwnerFacts(author(owner), status == null || draftStatus.equals(status) ? DefinitionState.DRAFT : DefinitionState.PUBLISHED, coauthors));
    }

    private static String author(String stored) {
        return stored == null || stored.isBlank() ? null : stored;
    }

    public static final class Denied extends ResponseStatusException {
        private final String code;

        public Denied(Decision decision) {
            super(HttpStatus.FORBIDDEN, decision.reason());
            this.code = decision.code();
            getBody().setProperty("code", code);
        }

        public String code() { return code; }
    }
}
