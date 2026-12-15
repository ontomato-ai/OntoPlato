package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.episteme.EpistemeGovernance;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import java.sql.ResultSet;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import org.junit.jupiter.api.Test;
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
    void presetsReceiveEditLevelInTheDomainsAdministratorObjectPolicy(String existingPolicyId) throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var store = mock(JdbcAuthorizationStore.class);
        var posts = mock(PostSvc.class);
        var links = mock(SysRolePostRltDao.class);
        var administrator = mock(ResultSet.class);
        when(administrator.getString("role_id")).thenReturn("admin-role");
        when(administrator.getString("policy_id")).thenReturn(existingPolicyId);
        when(jdbc.query(contains("WHERE r.domain_id = ? AND r.role_type = 1"), any(RowMapper.class),
                eq(PolicyTypes.OBJECT), eq(PolicyTypes.OBJECT), eq(EpistemeGovernance.OPERATOR_POLICY_NAME),
                eq(DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME),
                eq(DomainDefaultPolicies.LEGACY_UPGRADE_ADMIN_POLICY_NAME), eq("domain")))
                .thenAnswer(call -> {
                    RowMapper<?> mapper = call.getArgument(1);
                    return List.of(mapper.mapRow(administrator, 0));
                });
        when(posts.createPresetPolicy(any(SysPost.class))).thenReturn("admin-policy");
        var policies = new PresetAgentRolePolicies(jdbc, store, posts, links);

        policies.initialize("domain", List.of("preset"));

        if (existingPolicyId == null) {
            var createdPolicy = ArgumentCaptor.forClass(SysPost.class);
            verify(posts).createPresetPolicy(createdPolicy.capture());
            assertEquals("domain", createdPolicy.getValue().getDomainId());
            assertEquals(DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME, createdPolicy.getValue().getPostName());
            assertEquals(PolicyTypes.OBJECT, createdPolicy.getValue().getPostType());
            var createdLink = ArgumentCaptor.forClass(SysRolePostRlt.class);
            verify(links).insert(createdLink.capture());
            assertEquals("admin-role", createdLink.getValue().getRoleId());
            assertEquals("admin-policy", createdLink.getValue().getPostId());
            assertEquals(PolicyTypes.OBJECT, createdLink.getValue().getPostType());
        } else {
            verifyNoInteractions(posts, links);
        }
        verify(store).grantObject(new ObjectGrant("admin-policy", new ObjectTarget("domain", Kind.AGENT, "preset"), Verb.EDIT, null));
        verifyNoMoreInteractions(store);
    }

    @Test
    void createsSuffixedPresetPolicyWhenUnlinkedSameNameObjectPolicyExists() throws Exception {
        var stored = new ArrayList<SysPost>();
        var existing = new SysPost();
        existing.setId("existing-obj");
        existing.setDomainId("domain");
        existing.setPostName(DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME);
        existing.setPostType(PolicyTypes.OBJECT);
        existing.setParentId("0");
        existing.setFullData(0);
        stored.add(existing);

        var postDao = mock(SysPostDao.class);
        when(postDao.queryList(any(CSysPost.class))).thenAnswer(call -> {
            CSysPost query = call.getArgument(0);
            return stored.stream()
                    .filter(row -> query.getDomainIdEqual() == null || query.getDomainIdEqual().equals(row.getDomainId()))
                    .filter(row -> query.getPostType() == null || Objects.equals(query.getPostType(), row.getPostType()))
                    .filter(row -> query.getPostNameEqual() == null || query.getPostNameEqual().equals(row.getPostName()))
                    .toList();
        });
        when(postDao.insert(any(SysPost.class))).thenAnswer(call -> {
            SysPost inserted = call.getArgument(0);
            inserted.setId("preset-policy-2");
            stored.add(inserted);
            return inserted.getId();
        });

        var jdbc = mock(JdbcTemplate.class);
        var store = mock(JdbcAuthorizationStore.class);
        var links = mock(SysRolePostRltDao.class);
        var administrator = mock(ResultSet.class);
        when(administrator.getString("role_id")).thenReturn("admin-role");
        when(administrator.getString("policy_id")).thenReturn(null);
        when(jdbc.query(contains("WHERE r.domain_id = ? AND r.role_type = 1"), any(RowMapper.class),
                eq(PolicyTypes.OBJECT), eq(PolicyTypes.OBJECT), eq(EpistemeGovernance.OPERATOR_POLICY_NAME),
                eq(DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME),
                eq(DomainDefaultPolicies.LEGACY_UPGRADE_ADMIN_POLICY_NAME), eq("domain")))
                .thenAnswer(call -> {
                    RowMapper<?> mapper = call.getArgument(1);
                    return List.of(mapper.mapRow(administrator, 0));
                });

        var postSvc = new PostSvcImpl(postDao, null, links, mock(DomainMemberPolicy.class));
        var policies = new PresetAgentRolePolicies(jdbc, store, postSvc, links);
        policies.initialize("domain", List.of("preset"));

        assertEquals(2, stored.size());
        assertEquals(DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME + " 2", stored.get(1).getPostName());
        var createdLink = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(links).insert(createdLink.capture());
        assertEquals("admin-role", createdLink.getValue().getRoleId());
        assertEquals("preset-policy-2", createdLink.getValue().getPostId());
    }
}
