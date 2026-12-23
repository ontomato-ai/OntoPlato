package io.ontomato.dataengine.applications;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationShareLinkRepository.Link;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.util.ApiKeyRequest;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.Instant;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeFormatterBuilder;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.function.Supplier;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import lombok.RequiredArgsConstructor;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
@RequiredArgsConstructor
public class ApplicationShareLinks {
    public static final String TYPE = "platform:ApplicationShareLink";
    public static final String HEADER = "X-Ontomato-Share";
    private static final int REQUESTS_PER_MINUTE = 600;
    private static final SecureRandom RANDOM = new SecureRandom();

    private final ApplicationShareLinkRepository links;
    private final ApplicationCatalog catalog;
    private final AuditLogDao audit;
    private final DomainMembershipSvc memberships;
    private final MemberSubjectDirectory members;
    private final UserSvc users;
    private final SaTokenIdentityService identity;
    private final AuthorizationSubjects subjects;
    private final AuthorizationService authorization;
    private final WorkbenchServiceAuthentication workbench;
    private final SSOProps sso;

    public record Create(String applicationId, String startAddress, String executionUserId, Long expiresAt) {}
    public record Created(Link link, String token) {}
    public record Options(boolean canSelectOther, List<AgentExecutionIdentity.Option> users, boolean hasMore) {}
    public record ExternalAccess(String applicationId, String startAddress) {}
    private record Resolved(Link link, ApplicationShareContext scope) {}

    @Transactional
    public Created create(HttpServletRequest request, Create input) {
        var creator = currentCreator(request);
        String selected = input.executionUserId() == null ? creator.getId() : input.executionUserId();
        if (!creator.getId().equals(selected)) requireAdministrator(creator);
        long now = System.currentTimeMillis();
        if (input.expiresAt() != null && input.expiresAt() <= now)
            throw refusal(HttpStatus.BAD_REQUEST, "SHARE_EXPIRATION_PAST", "expirationPast");
        String address = path(input.startAddress());
        var uses = requireShareable(creator.getDomainId(), input.applicationId());
        if (memberships.identity(selected, creator.getDomainId()) == null)
            throw refusal(HttpStatus.FORBIDDEN, "SHARE_MEMBER_NOT_ELIGIBLE", "memberNotEligible");
        var scope = executionContext(creator.getDomainId(), input.applicationId(), uses, selected, input.expiresAt());
        requireStartingEntry(scope, address);
        int query = input.startAddress().indexOf('?');
        String startAddress = query == -1 ? address : address + input.startAddress().substring(query);
        var link = new Link(UUID.randomUUID().toString(), creator.getDomainId(), scope.applicationId(),
                startAddress, selected, creator.getId(), input.expiresAt(), null, now, 0, null);
        var bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        var token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        links.create(link, hash(token));
        audit(creator, link.id(), AuditLog.OPERATION_ADD, now);
        return new Created(link, token);
    }

    public Options options(HttpServletRequest request, String applicationId, String address, String keyword, int page, int size) {
        var creator = currentCreator(request);
        requirePage(page, size);
        String path = path(address);
        var domainId = creator.getDomainId();
        var uses = requireShareable(domainId, applicationId);
        boolean administrator = isAdministrator(creator);
        if (!administrator) return new Options(false, List.of(), false);
        var candidates = users.getUserInfoPage(page, size, keyword, domainId);
        var eligible = candidates.getData().stream()
                .filter(user -> canStart(domainId, applicationId, uses, user.getId(), path))
                .map(user -> new AgentExecutionIdentity.Option(user.getId(), user.getUserName())).toList();
        return new Options(true, eligible, page < candidates.getTotalPages());
    }

    public Supplier<JSONObject> prepareManagementList(HttpServletRequest request, Map<String, Object> parameters, Locale locale) {
        var creator = currentCreator(request);
        var scope = parameters.getOrDefault("scope", "mine");
        if ("domain".equals(scope)) requireAdministrator(creator);
        else if (!"mine".equals(scope)) throw ApplicationCatalog.bad("Invalid share link scope");

        var cursor = parameters.getOrDefault("cursor", "0");
        if (!(cursor instanceof String offset) || !offset.matches("[0-9]{1,12}"))
            throw ApplicationCatalog.bad("Invalid share link cursor");
        var size = parameters.getOrDefault("size", 50);
        if (!(size instanceof Integer limit) || limit < 1 || limit > 100)
            throw ApplicationCatalog.bad("Invalid share link page size");

        return () -> managementList(creator.getDomainId(), "mine".equals(scope) ? creator.getId() : null,
                Long.parseLong(offset), limit, locale);
    }

    private static final DateTimeFormatter TIMESTAMP = new DateTimeFormatterBuilder().appendInstant(3).toFormatter();

    private JSONObject managementList(String domainId, String creatorId, long offset, int size, Locale locale) {
        var page = links.list(domainId, creatorId, offset, size + 1);
        var copy = PanelOperationBundles.bundle("application_share_links", locale);
        var fieldLabels = new JSONObject();
        for (String field : List.of("applicationName", "startAddress", "executionMember", "creator", "expiresAt",
                "status", "accessCount", "lastAccessAt")) {
            fieldLabels.put(field, copy.getString(field));
        }

        var visible = page.stream().limit(size).toList();
        var appIds = visible.stream().map(Link::applicationId).collect(Collectors.toSet());
        var names = catalog.namesInDomain(domainId, appIds, locale);
        var memberIds = visible.stream().flatMap(link -> Stream.of(link.executionUserId(), link.creatorId()))
                .collect(Collectors.toSet());
        var memberNames = members.displayNamesInDomain(domainId, memberIds);
        long now = System.currentTimeMillis();
        var rows = visible.stream().map(link -> {
            String applicationName = names.getOrDefault(link.applicationId(), link.applicationId());
            String executionMember = memberNames.getOrDefault(link.executionUserId(), link.executionUserId());
            String creator = memberNames.getOrDefault(link.creatorId(), link.creatorId());
            String status = link.revokedAt() != null ? "revoked"
                    : link.expiresAt() != null && link.expiresAt() <= now ? "expired" : "active";
            var fields = JSONObject.of("applicationName", applicationName, "startAddress", link.startAddress(),
                    "executionMember", executionMember, "creator", creator,
                    "status", status, "accessCount", link.accessCount());
            // Record fields omit empty values instead of carrying null.
            if (link.expiresAt() != null) fields.put("expiresAt", formatTime(link.expiresAt()));
            if (link.lastAccessAt() != null) fields.put("lastAccessAt", formatTime(link.lastAccessAt()));
            String statusLabel = "active".equals(status) && link.expiresAt() == null
                    ? copy.getString("activePermanent")
                    : copy.getString(status);
            var valueLabels = JSONObject.of("status", statusLabel);
            return JSONObject.of("className", TYPE, "primaryKey", link.id(),
                    "label", applicationName, "fields", fields, "valueLabels", valueLabels);
        }).toList();
        boolean hasMore = page.size() > size;
        var result = JSONObject.of("rows", rows, "fieldLabels", fieldLabels, "hasMore", hasMore);
        if (hasMore) result.put("nextCursor", Long.toString(offset + size));
        return result;
    }

    @Transactional
    public void revoke(HttpServletRequest request, String id) {
        var creator = currentCreator(request);
        long now = System.currentTimeMillis();
        if (!links.revoke(id, creator.getDomainId(), creator.getId(), isAdministrator(creator), now))
            throw new PlatformRefusalException(HttpStatus.NOT_FOUND, "SHARE_NOT_FOUND", "Active share link not found");
        audit(creator, id, AuditLog.OPERATION_DEL, now);
    }

    /** Only explicitly shared, Workbench-authenticated read endpoints call this resolver. */
    public ApplicationShareContext resolve(HttpServletRequest request) {
        return resolveLink(request).scope();
    }

    public ExternalAccess admitExternalRequest(HttpServletRequest request) {
        var resolved = resolveLink(request);
        var link = resolved.link();
        long minute = Math.floorDiv(System.currentTimeMillis(), 60_000) * 60_000;
        if (!links.countRequest(link.id(), minute, REQUESTS_PER_MINUTE))
            throw new PlatformRefusalException(HttpStatus.TOO_MANY_REQUESTS, "SHARE_RATE_LIMITED", "Share link request limit reached");
        return new ExternalAccess(link.applicationId(), link.startAddress());
    }

    private Resolved resolveLink(HttpServletRequest request) {
        workbench.authenticate(request);
        if (request.getHeader("tk") != null || request.getParameter("tk") != null
                || request.getHeader("X-API-Key") != null || request.getHeader(sso.getApiKeyHeaderName()) != null
                || request.getParameter("apiKey") != null || ApiKeyRequest.current() != null
                || request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null
                || request.getHeader(AgentExecutionScope.CALLER_HEADER) != null)
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "SHARE_CREDENTIAL_CONFLICT", "Other credentials cannot accompany a share link");
        String token = request.getHeader(HEADER);
        if (token == null || !token.matches("[A-Za-z0-9_-]{43}")) throw unavailable();
        var link = links.find(hash(token));
        if (link == null || link.revokedAt() != null
                || link.expiresAt() != null && link.expiresAt() <= System.currentTimeMillis())
            throw unavailable();
        return new Resolved(link, executionContext(link.domainId(), link.applicationId(),
                link.executionUserId(), link.expiresAt()));
    }

    private User currentCreator(HttpServletRequest request) {
        if (request.getHeader(HEADER) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null
                || request.getHeader(AgentExecutionScope.CALLER_HEADER) != null
                || request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || !identity.isInteractiveLogin())
            throw new PlatformRefusalException(HttpStatus.UNAUTHORIZED, "UNAUTHENTICATED", "A signed-in domain member is required");
        var user = identity.verifyWorkbenchPanelViewer();
        if (user == null || user.getDomainId() == null) throw unavailable();
        var member = memberships.identity(user.getId(), user.getDomainId());
        if (member == null) throw unavailable();
        return member;
    }

    private boolean isAdministrator(User user) {
        return subjects.resolveRoles(user.getDomainId(), user.getId()).administrator();
    }

    private void requireAdministrator(User user) {
        if (!isAdministrator(user))
            throw refusal(HttpStatus.FORBIDDEN, "SHARE_ADMIN_REQUIRED", "adminRequired");
    }

    /** A visit to a link whose application can no longer be shared finds the link unavailable. */
    private ApplicationShareContext executionContext(String domainId, String applicationId, String userId, Long expiresAt) {
        return executionContext(domainId, applicationId,
                catalog.shareablePanelUses(domainId, applicationId).orElseThrow(ApplicationShareLinks::unavailable),
                userId, expiresAt);
    }

    private Set<String> requireShareable(String domainId, String applicationId) {
        return catalog.shareablePanelUses(domainId, applicationId)
                .orElseThrow(() -> refusal(HttpStatus.FORBIDDEN, "SHARE_APPLICATION_NOT_SHAREABLE", "notShareable"));
    }

    /** A refusal the signed-in sharer reads in the create dialog, in the request's language. */
    private static PlatformRefusalException refusal(HttpStatus status, String code, String key) {
        return new PlatformRefusalException(status, code,
                PanelOperationBundles.bundle("application_share_links", LocaleContextHolder.getLocale()).getString(key));
    }

    private ApplicationShareContext executionContext(String domainId, String applicationId, Set<String> uses,
            String userId, Long expiresAt) {
        var user = memberships.identity(userId, domainId);
        if (user == null) throw unavailable();
        var entryIds = uses.stream().map(use -> ApplicationCatalog.entryTarget(domainId, applicationId, use).id())
                .collect(Collectors.toUnmodifiableSet());
        var limit = new ApplicationShareContext.Limit(domainId, applicationId, entryIds);
        var subject = authorization.resolveSubject(new VerifiedIdentity(domainId, identity.workbenchSubjectId(user), limit))
                .withJavaUserId(user.getId());
        return new ApplicationShareContext(applicationId, user, subject, expiresAt);
    }

    private boolean canStart(String domainId, String applicationId, Set<String> uses, String userId, String path) {
        try {
            requireStartingEntry(executionContext(domainId, applicationId, uses, userId, null), path);
            return true;
        } catch (ResponseStatusException error) {
            if (error.getStatusCode().value() == 401 || error.getStatusCode().value() == 403
                    || error.getStatusCode().value() == 404) return false;
            throw error;
        }
    }

    private void requireStartingEntry(ApplicationShareContext scope, String path) {
        var entry = catalog.openPanelEntry(path, null, null, scope.subject());
        scope.requireApplication(entry.getString("applicationId"));
    }

    private static String path(String address) {
        if (address == null || address.contains("#")) throw ApplicationCatalog.bad("An application address is required");
        return ApplicationPanelUse.canonicalPath(address.split("\\?", 2)[0]);
    }

    private static void requirePage(int page, int size) {
        if (page < 1 || size < 1 || size > 100) throw ApplicationCatalog.bad("Invalid page or size");
    }

    static ResponseStatusException unavailable() {
        return new PlatformRefusalException(HttpStatus.UNAUTHORIZED, "SHARE_UNAVAILABLE", "The share link is unavailable");
    }

    private void audit(User actor, String id, String operation, long now) {
        var event = new AuditLog();
        event.setId(UUID.randomUUID().toString());
        event.setBussiness(AuditLog.BUSSINESS_APPLICATION_SHARE);
        event.setOperation(operation);
        event.setByAi(false);
        event.setUserId(actor.getId());
        event.setUserName(actor.getUserName());
        event.setDescription(id);
        event.setParamter(JSONObject.of("shareId", id).toJSONString());
        event.setOperateTime(now);
        audit.save(event, actor.getDomainId());
    }

    private static String formatTime(long epochMillis) {
        return TIMESTAMP.format(Instant.ofEpochMilli(epochMillis));
    }

    private static String hash(String token) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.US_ASCII)));
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException(error);
        }
    }
}
