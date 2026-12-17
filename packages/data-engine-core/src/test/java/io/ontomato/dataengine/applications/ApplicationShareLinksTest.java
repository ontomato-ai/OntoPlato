package io.ontomato.dataengine.applications;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.applications.ApplicationShareLinkRepository.Link;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

class ApplicationShareLinksTest {
    private final ApplicationShareLinkRepository repository = mock(ApplicationShareLinkRepository.class);
    private final ApplicationCatalog catalog = mock(ApplicationCatalog.class);
    private final DomainMembershipSvc memberships = mock(DomainMembershipSvc.class);
    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final ApplicationShareLinks links = new ApplicationShareLinks(repository, catalog, mock(AuditLogDao.class),
            memberships, mock(UserSvc.class), identity, subjects, authorization,
            new WorkbenchServiceAuthentication("workbench"), new SSOProps());

    @Test
    void shareIdentityIsRecheckedOnTheNextRequest() {
        var request = request();
        var member = mock(UserDetail.class);
        when(member.getId()).thenReturn("reader");
        when(identity.workbenchSubjectId(member)).thenReturn("reader");
        when(memberships.identity("reader", "domain")).thenReturn(member);
        when(catalog.shareablePanelUses("domain", "app-a")).thenReturn(Set.of("start"));
        when(authorization.resolveSubject(any())).thenAnswer(call ->
                new SubjectContext(call.getArgument(0), null, Map.of(), Set.of(), Set.of()));
        long now = System.currentTimeMillis();
        var active = link(now + 60_000, null);
        when(repository.find(anyString())).thenReturn(active);
        var resolved = links.resolve(request);
        assertEquals(active.expiresAt(), resolved.expiresAt());
        assertSame(member, resolved.user());

        when(repository.find(anyString())).thenReturn(link(null, now));
        assertStatus(HttpStatus.UNAUTHORIZED, () -> links.resolve(request));
        when(repository.find(anyString())).thenReturn(link(now - 1, null));
        assertStatus(HttpStatus.UNAUTHORIZED, () -> links.resolve(request));
        when(repository.find(anyString())).thenReturn(active);
        when(memberships.identity("reader", "domain")).thenReturn(null);
        assertStatus(HttpStatus.UNAUTHORIZED, () -> links.resolve(request));
    }

    @Test
    void serviceAuthenticationAndShareCredentialsAreExclusive() {
        var direct = new MockHttpServletRequest();
        direct.addHeader(ApplicationShareLinks.HEADER, "A".repeat(43));
        assertStatus(HttpStatus.FORBIDDEN, () -> links.resolve(direct));
        var mixed = request();
        mixed.addHeader("tk", "ordinary");
        assertStatus(HttpStatus.BAD_REQUEST, () -> links.resolve(mixed));
        var mixedKey = request();
        mixedKey.addHeader("X-API-Key", "ordinary");
        assertStatus(HttpStatus.BAD_REQUEST, () -> links.resolve(mixedKey));
        verifyNoInteractions(repository);
    }

    @Test
    void triggerManagementDoesNotConferTheDomainAdministratorRole() {
        var member = mock(UserDetail.class);
        when(member.getId()).thenReturn("operator");
        when(member.getDomainId()).thenReturn("domain");
        when(identity.isInteractiveLogin()).thenReturn(true);
        when(identity.verifyWorkbenchPanelViewer()).thenReturn(member);
        when(memberships.identity("operator", "domain")).thenReturn(member);
        when(subjects.resolveRoles("domain", "operator")).thenReturn(new RoleResolution(
                Set.of("trigger-managers"), Set.of("trigger-managers"), List.of(), Set.of(), Map.of(), false));
        var request = new MockHttpServletRequest();
        var input = new ApplicationShareLinks.Create("app-a", "/applications/app-a", "reader", null);
        assertStatus(HttpStatus.FORBIDDEN, () -> links.create(request, input));
        verifyNoInteractions(repository, authorization);
    }

    @Test
    void shareLimitAdmitsOnlyItsPublishedEntriesAndReadPrivileges() {
        var start = ApplicationCatalog.entryTarget("domain", "app-a", "start");
        var other = ApplicationCatalog.entryTarget("domain", "app-b", "start");
        var limit = new ApplicationShareContext.Limit("domain", "app-a", Set.of(start.id()));
        assertTrue(limit.permits(new Entry(start, null)));
        assertFalse(limit.permits(new Entry(other, null)));
        for (var kind : List.of(Kind.PANEL, Kind.PROJECTION, Kind.COMPONENT)) {
            assertTrue(limit.permits(new PublishedObjectRead(kind, Verb.USE)));
            assertFalse(limit.permits(new PublishedObjectRead(kind, Verb.VIEW)));
            assertFalse(limit.permits(new PublishedObjectRead(kind, Verb.EDIT)));
        }
        var metric = new ObjectTarget("domain", Kind.METRIC, "metric-id");
        var published = new OwnerFacts("author", DefinitionState.PUBLISHED);
        assertTrue(limit.permits(new ObjectAccess(metric, Verb.USE, published)));
        assertFalse(limit.permits(new ObjectAccess(metric, Verb.VIEW, published)));
        assertFalse(limit.permits(new ObjectAccess(metric, Verb.USE, new OwnerFacts("author", DefinitionState.DRAFT))));
        assertFalse(limit.permits(new PublishedObjectRead(Kind.METRIC, Verb.USE)));
        assertFalse(limit.permits(new PublishedObjectRead(Kind.AGENT, Verb.USE)));
        assertFalse(limit.permits(new Management("trigger.lifecycle.change")));
        assertFalse(limit.permits(new Action(new ObjectTarget("domain", Kind.ACTION, "action"), null, null, null)));
    }

    private static Link link(Long expires, Long revoked) {
        return new Link("share-id", "domain", "app-a", "/applications/app-a", "reader", "creator",
                expires, revoked, 0, 0, null);
    }

    private static MockHttpServletRequest request() {
        var request = new MockHttpServletRequest();
        request.addHeader(ApplicationShareLinks.HEADER, "A".repeat(43));
        request.addHeader(WorkbenchServiceAuthentication.HEADER, "workbench");
        return request;
    }

    private static void assertStatus(HttpStatus expected, Runnable call) {
        assertEquals(expected, assertThrows(ResponseStatusException.class, call::run).getStatusCode());
    }
}
