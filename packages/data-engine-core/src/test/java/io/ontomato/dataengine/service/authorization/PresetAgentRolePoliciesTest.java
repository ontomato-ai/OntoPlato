package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.sys.PostSvc;
import java.sql.ResultSet;
import java.util.List;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class PresetAgentRolePoliciesTest {
    @ParameterizedTest
    @NullSource
    @ValueSource(strings = "admin-policy")
    void presetsReceiveAllThreeVerbsInTheDomainsAdministratorObjectPolicy(String existingPolicyId) throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var store = mock(JdbcAuthorizationStore.class);
        var posts = mock(PostSvc.class);
        var links = mock(SysRolePostRltDao.class);
        var administrator = mock(ResultSet.class);
        when(administrator.getString("id")).thenReturn("admin-role");
        when(administrator.getString("role_name")).thenReturn("Administrators");
        when(administrator.getString("policy_id")).thenReturn(existingPolicyId);
        when(jdbc.query(contains("WHERE r.domain_id=? AND r.role_type=1"), any(RowMapper.class),
                eq(PolicyTypes.OBJECT), eq(PolicyTypes.OBJECT), eq("domain")))
                .thenAnswer(call -> {
                    RowMapper<?> mapper = call.getArgument(1);
                    return List.of(mapper.mapRow(administrator, 0));
                });
        when(posts.createPresetPolicy(any(SysPost.class))).thenReturn("admin-policy");
        var policies = new PresetAgentRolePolicies(jdbc, store, posts, links);

        policies.initialize("domain", List.of("preset"), true);

        if (existingPolicyId == null) {
            var createdPolicy = ArgumentCaptor.forClass(SysPost.class);
            verify(posts).createPresetPolicy(createdPolicy.capture());
            assertEquals("domain", createdPolicy.getValue().getDomainId());
            assertEquals(PolicyTypes.OBJECT, createdPolicy.getValue().getPostType());
            var createdLink = ArgumentCaptor.forClass(SysRolePostRlt.class);
            verify(links).insert(createdLink.capture());
            assertEquals("admin-role", createdLink.getValue().getRoleId());
            assertEquals("admin-policy", createdLink.getValue().getPostId());
            assertEquals(PolicyTypes.OBJECT, createdLink.getValue().getPostType());
        } else {
            verifyNoInteractions(posts, links);
        }
        for (Verb verb : List.of(Verb.USE, Verb.VIEW, Verb.EDIT)) {
            verify(store).grantObject(new ObjectGrant("admin-policy", new ObjectTarget("domain", Kind.AGENT, "preset"), verb, null));
        }
        verifyNoMoreInteractions(store);
    }
}
