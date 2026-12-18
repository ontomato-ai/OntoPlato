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
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

class ApplicationShareLinksTest {
    private final ApplicationShareLinkRepository repository = mock(ApplicationShareLinkRepository.class);
    private final ApplicationCatalog catalog = mock(ApplicationCatalog.class);
    private final DomainMembershipSvc memberships = mock(DomainMembershipSvc.class);
    private final MemberSubjectDirectory directory = mock(MemberSubjectDirectory.class);
    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final AuditLogDao audit = mock(AuditLogDao.class);
    private final WorkbenchServiceAuthentication workbench = new WorkbenchServiceAuthentication("workbench");
    private final ApplicationShareLinks links = new ApplicationShareLinks(repository, catalog, audit,
            memberships, directory, mock(UserSvc.class), identity, subjects, authorization,
            workbench, new SSOProps());

    @Test
    void shareIdentityIsRecheckedOnTheNextRequest() {
        var request = request();
        var member = mock(UserDetail.class);
        when(member.getId()).thenReturn("reader");
        when(identity.workbenchSubjectId(member)).thenReturn("reader");
        when(memberships.identity("reader", "domain")).thenReturn(member);
        when(catalog.shareablePanelUses("domain", "app-a")).thenReturn(Optional.of(Set.of("start")));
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
    void memberCanListAndRevokeOwnLinkWithoutAccessToItsApplication() {
        var request = signedInAs("creator", false);
        long futureExpiry = 4_102_444_800_123L;
        long lastVisit = 1_765_958_400_000L;
        var dated = new ApplicationShareLinkRepository.Link("share-dated", "domain", "app-a", "/applications/app-a",
                "reader", "creator", futureExpiry, null, 1L, 3L, lastVisit);
        when(repository.list("domain", "creator", 0, 51)).thenReturn(List.of(link(null, null), dated));
        when(catalog.namesInDomain("domain", Set.of("app-a"), Locale.ENGLISH)).thenReturn(Map.of("app-a", "Orders"));
        when(directory.displayNamesInDomain("domain", Set.of("reader", "creator")))
                .thenReturn(Map.of("reader", "Reader", "creator", "Creator"));
        when(repository.revoke(eq("share-id"), eq("domain"), eq("creator"), eq(false), anyLong())).thenReturn(true);

        var rows = links.prepareManagementList(request, Map.of(), Locale.ENGLISH).get().getJSONArray("rows");
        var permanentRow = rows.getJSONObject(0);
        assertEquals("share-id", permanentRow.getString("primaryKey"));
        assertEquals("Orders", permanentRow.getJSONObject("fields").getString("applicationName"));
        assertFalse(permanentRow.getJSONObject("fields").containsKey("expiresAt"));
        assertFalse(permanentRow.getJSONObject("fields").containsKey("lastAccessAt"));
        assertEquals("active", permanentRow.getJSONObject("fields").getString("status"));
        assertEquals("Active (Permanent)", permanentRow.getJSONObject("valueLabels").getString("status"));
        assertFalse(permanentRow.getJSONObject("valueLabels").containsKey("expiresAt"));

        var datedRow = rows.getJSONObject(1);
        assertEquals("2100-01-01T00:00:00.123Z", datedRow.getJSONObject("fields").getString("expiresAt"));
        assertEquals("2025-12-17T08:00:00.000Z", datedRow.getJSONObject("fields").getString("lastAccessAt"));
        assertEquals("Active", datedRow.getJSONObject("valueLabels").getString("status"));
        assertFalse(datedRow.getJSONObject("valueLabels").containsKey("expiresAt"));

        revokeFromPanel(request, "share-id");

        verify(catalog, never()).shareablePanelUses(anyString(), anyString());
        verifyNoInteractions(authorization);
        verify(audit).save(argThat(event -> AuditLog.OPERATION_DEL.equals(event.getOperation())
                && "share-id".equals(event.getDescription())), eq("domain"));
    }

    @Test
    void regularMemberCannotListDomainOrRevokeAnotherMembersShare() {
        var request = signedInAs("member", false);

        assertStatus(HttpStatus.FORBIDDEN, () -> links.prepareManagementList(request, Map.of("scope", "domain"), Locale.ENGLISH));
        verifyNoInteractions(repository);
        assertStatus(HttpStatus.NOT_FOUND, () -> revokeFromPanel(request, "share-id"));
        verify(repository).revoke(eq("share-id"), eq("domain"), eq("member"), eq(false), anyLong());
        verifyNoInteractions(audit);
    }

    @Test
    void effectiveDomainAdministratorUsesTheSameOperationOnAnotherMembersShare() {
        var request = signedInAs("administrator", true);
        when(repository.list("domain", null, 50, 11)).thenReturn(List.of());
        when(repository.revoke(eq("share-id"), eq("domain"), eq("administrator"), eq(true), anyLong())).thenReturn(true);

        links.prepareManagementList(request, Map.of("scope", "domain", "cursor", "50", "size", 10), Locale.ENGLISH).get();
        verify(repository).list("domain", null, 50, 11);
        revokeFromPanel(request, "share-id");
        verify(audit).save(argThat(event -> "administrator".equals(event.getUserId())), eq("domain"));
    }

    @Test
    void serviceAndShareCredentialsDoNotAdmitManagement() {
        var request = signedInAs("creator", false);
        request.addHeader(ApplicationShareLinks.HEADER, "A".repeat(43));
        assertStatus(HttpStatus.UNAUTHORIZED, () -> links.prepareManagementList(request, Map.of(), Locale.ENGLISH));
        assertStatus(HttpStatus.UNAUTHORIZED, () -> revokeFromPanel(request, "share-id"));

        when(identity.isInteractiveLogin()).thenReturn(false);
        var serviceOnly = new MockHttpServletRequest();
        serviceOnly.addHeader(WorkbenchServiceAuthentication.HEADER, "workbench");
        assertStatus(HttpStatus.UNAUTHORIZED, () -> links.prepareManagementList(serviceOnly, Map.of(), Locale.ENGLISH));
        assertStatus(HttpStatus.UNAUTHORIZED, () -> revokeFromPanel(serviceOnly, "share-id"));
        verifyNoInteractions(repository, audit);
    }

    private MockHttpServletRequest signedInAs(String id, boolean admin) {
        var member = mock(UserDetail.class);
        when(member.getId()).thenReturn(id);
        when(member.getDomainId()).thenReturn("domain");
        when(identity.isInteractiveLogin()).thenReturn(true);
        when(identity.verifyWorkbenchPanelViewer()).thenReturn(member);
        when(memberships.identity(id, "domain")).thenReturn(member);
        when(subjects.resolveRoles("domain", id)).thenReturn(
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), admin));
        var request = new MockHttpServletRequest();
        request.addHeader(WorkbenchServiceAuthentication.HEADER, "workbench");
        return request;
    }

    private void revokeFromPanel(MockHttpServletRequest request, String id) {
        new ApplicationShareLinksController(links, workbench).revokeFromPanel(request, new ApplicationShareLinksController.Revoke(id));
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

    @Test
    void sharingAnApplicationThatCannotBeSharedIsForbiddenNotUnauthenticated() {
        var member = mock(UserDetail.class);
        when(member.getId()).thenReturn("operator");
        when(member.getDomainId()).thenReturn("domain");
        when(identity.isInteractiveLogin()).thenReturn(true);
        when(identity.verifyWorkbenchPanelViewer()).thenReturn(member);
        when(memberships.identity("operator", "domain")).thenReturn(member);
        when(catalog.shareablePanelUses("domain", "home")).thenReturn(Optional.empty());
        var input = new ApplicationShareLinks.Create("home", "/home", null, null);
        var refusal = assertThrows(ResponseStatusException.class, () -> links.create(new MockHttpServletRequest(), input));
        assertEquals(HttpStatus.FORBIDDEN, refusal.getStatusCode());
        assertFalse(refusal.getReason() == null || refusal.getReason().isBlank());
        verifyNoInteractions(repository, authorization);
    }

    private static void assertStatus(HttpStatus expected, Runnable call) {
        assertEquals(expected, assertThrows(ResponseStatusException.class, call::run).getStatusCode());
    }
}
