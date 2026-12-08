package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.*;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import io.ontomato.dataengine.service.sys.PostSvc;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class EpistemeGovernanceTest {
    @Test void installationNeverAttachesASecondPolicyToTheReservedDomainMemberRole() {
        var policies = mock(PostSvc.class); var posts = mock(SysPostDao.class); var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class); var grants = mock(JdbcAuthorizationStore.class); var roles = mock(SysRoleDao.class);
        var user = new QueryAccessService.GrantUser("installer", "test-domain");
        var member = new SysRole(); member.setId("a-member"); member.setRoleType(2);
        var admin = new SysRole(); admin.setId("z-admin"); admin.setRoleType(1);
        when(roles.queryList(any())).thenReturn(List.of(member, admin));
        when(authorization.subject(user)).thenReturn(new SubjectContext(new VerifiedIdentity("test-domain", "installer", CredentialLimit.UNRESTRICTED),
            new RoleResolution(Set.of("a-member", "z-admin"), Set.of(), List.of(), Set.of(), Map.of(), true), Map.of(), Set.of(), Set.of()));
        when(posts.queryList(any())).thenReturn(List.of()); when(policies.saveOrUpdate(any())).thenReturn("episteme-policy");
        when(bindings.queryList(any())).thenReturn(List.of());
        new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles).install(user);
        var captured = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(bindings).insert(captured.capture());
        assertEquals("z-admin", captured.getValue().getRoleId());
        assertNotEquals(member.getId(), captured.getValue().getRoleId());
    }

    @Test void aSubjectWithoutAnAdministratorRoleCannotCreateAnInstallationPolicy() {
        var policies = mock(PostSvc.class); var posts = mock(SysPostDao.class); var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class); var grants = mock(JdbcAuthorizationStore.class); var roles = mock(SysRoleDao.class);
        var user = new QueryAccessService.GrantUser("reader", "test-domain");
        var member = new SysRole(); member.setId("member"); member.setRoleType(2);
        when(roles.queryList(any())).thenReturn(List.of(member));
        when(authorization.subject(user)).thenReturn(new SubjectContext(new VerifiedIdentity("test-domain", "reader", CredentialLimit.UNRESTRICTED),
            new RoleResolution(Set.of("member"), Set.of(), List.of(), Set.of(), Map.of(), false), Map.of(), Set.of(), Set.of()));
        assertThrows(IllegalArgumentException.class, () -> new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles).install(user));
        verifyNoInteractions(policies, posts, bindings, grants);
    }
}
