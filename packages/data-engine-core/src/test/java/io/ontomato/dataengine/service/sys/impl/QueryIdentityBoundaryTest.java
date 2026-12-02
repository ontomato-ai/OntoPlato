package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.identity.SaTokenIdentityService;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

class QueryIdentityBoundaryTest {
  @Test
  void restoredQueryActorsMustStillBeActiveMembersOfTheSameDomain() {
    var memberships = mock(DomainMembershipSvc.class);
    var service = new SaTokenIdentityService(mock(UserPermissionSvc.class), memberships);
    when(memberships.identity("user", "domain")).thenReturn(new io.ontomato.dataengine.service.sys.bean.UserDetail());
    assertDoesNotThrow(() -> service.requireQueryAccess("user", "domain"));
    assertEquals(403, assertThrows(ResponseStatusException.class,
        () -> service.requireQueryAccess("user", "other-domain")).getStatusCode().value());
    when(memberships.identity("user", "domain")).thenReturn(null);
    assertEquals(403, assertThrows(ResponseStatusException.class,
        () -> service.requireQueryAccess("user", "domain")).getStatusCode().value());
  }

  @Test
  void anExpiredBrowserCredentialKeepsItsUnauthorizedStatus() {
    var service = spy(new SaTokenIdentityService(mock(UserPermissionSvc.class), mock(DomainMembershipSvc.class)));
    doReturn(null).when(service).getCurrentUser();
    assertEquals(401, assertThrows(ResponseStatusException.class, service::requireQueryAccess).getStatusCode().value());
  }

  @Test
  void delegationCannotExtendAnExpiringOrExpiredCredential() {
    try (var identity = mockStatic(StpUtil.class)) {
      var service = new SaTokenIdentityService(mock(UserPermissionSvc.class), mock(DomainMembershipSvc.class));
      identity.when(StpUtil::getTokenTimeout).thenReturn(30L);
      long started = System.currentTimeMillis(), expires = service.getCurrentCredentialExpiresAt();
      assertTrue(expires >= started + 30000 && expires <= System.currentTimeMillis() + 30000);
      identity.when(StpUtil::getTokenTimeout).thenReturn(-2L);
      assertEquals(
          401,
          assertThrows(ResponseStatusException.class, service::getCurrentCredentialExpiresAt)
              .getStatusCode()
              .value());
      identity.when(StpUtil::getTokenTimeout).thenReturn(-1L);
      assertNull(service.getCurrentCredentialExpiresAt());
    }
  }
}
