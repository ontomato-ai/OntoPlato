package io.ontomato.dataengine.panelreads;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.annotation.JsonSubTypes;
import com.fasterxml.jackson.annotation.JsonTypeInfo;
import io.ontomato.dataengine.applications.ApplicationCatalog.PanelReadRegistration;
import io.ontomato.dataengine.applications.ApplicationShareLinks;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.logging.ServiceLogContext;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectVisibilityRange;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import jakarta.servlet.http.HttpServletRequest;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
public final class WorkbenchPanelReadsController {
    public static final String PATH = "/internal/workbench-panel-reads";
    /** Set only after the batch boundary has proved that a routine successful completion carries no useful event. */
    public static final String OMIT_SUCCESSFUL_COMPLETION = PATH + ".omitSuccessfulCompletion";

    @JsonTypeInfo(use = JsonTypeInfo.Id.NAME, property = "kind")
    @JsonSubTypes({@JsonSubTypes.Type(value = Open.class, name = "open"),
        @JsonSubTypes.Type(value = Locate.class, name = "locate"),
        @JsonSubTypes.Type(value = Read.class, name = "read"),
        @JsonSubTypes.Type(value = AdmitEntry.class, name = "admit-entry")})
    public sealed interface Request permits Open, Locate, Read, AdmitEntry {}

    public record Open(Entry entry, List<VisibleKind> visibleKinds) implements Request {}
    public record Locate(List<EntryKey> entries) implements Request {}
    public record Read(ViewerKey viewer, List<ReadItem> reads) implements Request {}
    public record AdmitEntry(String applicationId, String useId, String panelId) implements Request {}
    public record Entry(String path, String applicationId, String useId) {}
    public record EntryKey(String applicationId, String useId, SourceKind kind) {}
    public record VisibleKind(Kind kind, Set<Verb> verbs) {}
    public enum SourceKind { @JsonProperty("registered") REGISTERED, @JsonProperty("frame") FRAME,
        /** No application placement: the owner judges the read using the verified viewer's authority. */
        @JsonProperty("direct") DIRECT }
    public record Source(SourceKind kind, String applicationId, String useId) {}
    public record Registration(String panelId, String framePanelId, Map<String, Map<String, Object>> inputs) {}
    public record Use(ObjectTarget target, OwnerFacts ownerFacts) {}
    public enum ReadAction { @JsonProperty("append") APPEND, @JsonProperty("admit") ADMIT }
    public record Call(String type, String name, Map<String, Object> parameters, List<String> rowOperations,
                       ReadAction action, Object position) {}
    public record PersonalPlacement(String panelId, String projectionId) {}
    public record ReadItem(Source source, Registration registration, List<Use> uses, List<VisibleKind> visibleKinds,
                           Call call, Long timeoutMs, PersonalPlacement personalPlacement) {
        public ReadItem(Source source, Registration registration, List<Use> uses, List<VisibleKind> visibleKinds,
                        Call call, Long timeoutMs) {
            this(source, registration, uses, visibleKinds, call, timeoutMs, null);
        }
    }

    /** Workbench-owned reads use this identity, not a transferable authorization decision. */
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record Viewer(String userId, String domainId, String userName, Boolean interactiveLogin, String membershipId,
                         Long membershipSeq) {
        public Viewer(String userId, String domainId, String userName) {
            this(userId, domainId, userName, null, null);
        }

        public Viewer(String userId, String domainId, String userName, Boolean interactiveLogin) {
            this(userId, domainId, userName, interactiveLogin, null);
        }

        public Viewer(String userId, String domainId, String userName, Boolean interactiveLogin, String membershipId) {
            this(userId, domainId, userName, interactiveLogin, membershipId, null);
        }
    }
    public record ViewerKey(String userId, String domainId) {}
    public record OpenResult(JSONObject entry, Map<Kind, Map<Verb, ObjectVisibilityRange>> visibility, Viewer viewer) {}
    public record LocateResult(Viewer viewer, List<LocatedEntry> entries) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record LocatedEntry(String kind, PanelReadRegistration entry, Integer status, String code, String error,
                               Map<String, Object> params) {}
    public record ReadResult(Viewer viewer, List<ItemResult> results) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record AdmitEntryResult(Viewer viewer, Status status, String code, String reason,
                                   Map<String, Object> params) {}
    public enum Status {
        @JsonProperty("ready") READY, @JsonProperty("empty") EMPTY,
        @JsonProperty("forbidden") FORBIDDEN, @JsonProperty("error") ERROR
    }
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record ItemResult(Status status, String code, String error, Object payload,
                             Map<Kind, Map<Verb, ObjectVisibilityRange>> visibility, Object rowOperations,
                             List<?> items, Object next, Object position, Boolean gap, Long readAfterMs,
                             Integer rereadAfterMs, List<String> sourceObjectTypes, Map<String, Object> params) {
        public ItemResult(Status status, String code, String error, Object payload,
                          Map<Kind, Map<Verb, ObjectVisibilityRange>> visibility) {
            this(status, code, error, payload, visibility, null);
        }

        public ItemResult(Status status, String code, String error, Object payload,
                          Map<Kind, Map<Verb, ObjectVisibilityRange>> visibility, Object rowOperations) {
            this(status, code, error, payload, visibility, rowOperations, null, null, null, null, null, null, null, null);
        }
    }

    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final AuthorizationService authorization;
    private final WorkbenchPanelReads reads;
    private final ApplicationShareLinks shares;
    private final DomainMembershipSvc memberships;

    WorkbenchPanelReadsController(WorkbenchServiceAuthentication workbench, SaTokenIdentityService identity,
                                  AuthorizationService authorization, WorkbenchPanelReads reads, ApplicationShareLinks shares) {
        this(workbench, identity, authorization, reads, shares, null);
    }

    @Autowired
    WorkbenchPanelReadsController(WorkbenchServiceAuthentication workbench, SaTokenIdentityService identity,
                                  AuthorizationService authorization, WorkbenchPanelReads reads,
                                  ApplicationShareLinks shares, DomainMembershipSvc memberships) {
        this.workbench = workbench;
        this.identity = identity;
        this.authorization = authorization;
        this.reads = reads;
        this.shares = shares;
        this.memberships = memberships;
    }

    @Owned
    @PostMapping(PATH)
    public Object execute(HttpServletRequest servlet, @RequestBody Request request) {
        long start = System.nanoTime();
        workbench.authenticate(servlet);
        var share = servlet.getHeader(ApplicationShareLinks.HEADER) == null ? null : shares.resolve(servlet);
        var user = share == null ? verifiedUser(servlet) : share.user();
        ServiceLogContext.user(user);
        boolean interactiveLogin = share == null && identity.interactiveLogin(servlet, user);
        var membership = share == null && !blank(user.getDomainId()) && memberships != null
                ? memberships.get(user.getId(), user.getDomainId()) : null;
        var viewer = new Viewer(identity.workbenchSubjectId(user), user.getDomainId(), user.getUserName(),
                interactiveLogin, membership == null ? null : membership.getId(),
                membership == null ? null : membership.getMembershipSeq());
        String caller = servlet.getHeader(AgentExecutionScope.CALLER_HEADER);
        if (caller != null && !(request instanceof Read))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Caller scope requires a panel read batch");
        return switch (request) {
            case Locate locate -> reads.locate(locate, viewer, share);
            case Open open -> {
                var result = reads.open(open, share == null ? subject(viewer) : share.subject(), viewer);
                if (share != null) share.requireApplication(result.entry().getString("applicationId"));
                yield result;
            }
            case AdmitEntry admit -> {
                if (share != null) {
                    share.requireApplication(admit.applicationId());
                    if (admit.panelId() != null) throw new ResponseStatusException(HttpStatus.FORBIDDEN);
                }
                yield reads.admitEntry(admit, share == null ? subject(viewer) : share.subject(), viewer);
            }
            case Read read -> {
                if (read.viewer() == null || blank(read.viewer().userId()) || blank(read.viewer().domainId()))
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected viewer identity and domain are required");
                if (!viewer.userId().equals(read.viewer().userId()) || !viewer.domainId().equals(read.viewer().domainId()))
                    throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The viewer changed between panel read requests");
                if (read.reads() == null)
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A reads array is required");
                if (read.reads().isEmpty())
                    yield new ReadResult(viewer, List.of());
                var subject = share == null ? subject(viewer).withJavaUserId(user.getId()) : share.subject();
                var result = reads.read(read, subject, viewer, user, share, start, LocaleContextHolder.getLocale(),
                    Objects.requireNonNullElse(servlet.getHeader("Accept-Language"), "en"),
                    caller);
                if (successfulPositionedAppends(read.reads(), result.results()))
                    servlet.setAttribute(OMIT_SUCCESSFUL_COMPLETION, true);
                yield result;
            }
        };
    }

    private static boolean successfulPositionedAppends(List<ReadItem> items, List<ItemResult> results) {
        if (items.isEmpty() || results.size() != items.size()) return false;
        for (int index = 0; index < items.size(); index++)
            if (!successfulPositionedAppend(items.get(index), results.get(index))) return false;
        return true;
    }

    private static boolean successfulPositionedAppend(ReadItem item, ItemResult result) {
        var call = item == null ? null : item.call();
        return call != null && call.action() == ReadAction.APPEND && validPosition(call.position())
            && result.status() == Status.READY && result.items() != null && validPosition(result.next())
            && (result.items().isEmpty() || validPosition(result.position()))
            && result.readAfterMs() != null && result.readAfterMs() >= 0
            && !(result.items().isEmpty() && Boolean.TRUE.equals(result.gap()));
    }

    private static boolean validPosition(Object value) {
        if (value instanceof String text) return !text.isEmpty() && text.length() <= 1000;
        if (value instanceof Byte || value instanceof Short || value instanceof Integer || value instanceof Long)
            return ((Number) value).longValue() >= 0;
        if (value instanceof BigInteger integer) return integer.signum() >= 0;
        if (value instanceof BigDecimal decimal) return decimal.signum() >= 0 && decimal.stripTrailingZeros().scale() <= 0;
        if (value instanceof Double || value instanceof Float) {
            double number = ((Number) value).doubleValue();
            return Double.isFinite(number) && number >= 0 && Math.rint(number) == number;
        }
        return false;
    }

    private AuthorizationService.SubjectContext subject(Viewer viewer) {
        return authorization.resolveSubject(new VerifiedIdentity(viewer.domainId(), viewer.userId(), CredentialLimit.UNRESTRICTED));
    }

    private User verifiedUser(HttpServletRequest request) {
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null)
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Ordinary user authentication is required");
        var user = identity.verifyWorkbenchPanelViewer();
        if (user == null || !user.isEnable() || blank(user.getId()))
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "An active user is required");
        if (blank(user.getDomainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "A business domain is required");
        return user;
    }

    static boolean blank(String value) {
        return value == null || value.isBlank();
    }
}
