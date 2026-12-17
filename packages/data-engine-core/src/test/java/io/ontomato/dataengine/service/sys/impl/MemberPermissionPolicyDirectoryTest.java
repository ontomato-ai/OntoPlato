package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.*;
import static io.ontomato.dataengine.service.OntologyNeighborFacts.ID_PADDING;

import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import java.sql.ResultSet;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.support.SqlArrayValue;

class MemberPermissionPolicyDirectoryTest {
    @Test void eachReadBindsTheDomainAndProjectsOnlyItsOwnRecords() throws Exception {
        var db = mock(JdbcTemplate.class);
        var row = mock(ResultSet.class);
        when(row.getString("id")).thenReturn("post");
        when(row.getString("post_name")).thenReturn("Data");
        when(row.getObject("post_type", Integer.class)).thenReturn(2);
        when(row.getInt("full_data")).thenReturn(1);
        when(row.getString("parent_id")).thenReturn("0");
        when(row.getString("role_id")).thenReturn("role");
        when(row.getString("post_id")).thenReturn("post");
        when(row.getString("class_name")).thenReturn("Orders");
        when(row.getString("type_id")).thenReturn("Orders");
        when(db.query(anyString(), any(RowMapper.class), eq("domain"))).thenAnswer(call ->
            List.of(call.<RowMapper<?>>getArgument(1).mapRow(row, 0)));
        when(db.query(anyString(), any(RowMapper.class), eq("domain"), any(SqlArrayValue.class))).thenAnswer(call ->
            List.of(call.<RowMapper<?>>getArgument(1).mapRow(row, 0)));
        when(db.query(anyString(), any(RowMapper.class), eq("domain"), eq(PolicyTypes.BUSINESS_DATA),
            eq(PolicyTypes.FULL_DATA_FLAG))).thenAnswer(call ->
            List.of(call.<RowMapper<?>>getArgument(1).mapRow(row, 0)));
        when(db.query(anyString(), any(RowMapper.class), eq(ID_PADDING), eq("domain"),
            eq(PolicyTypes.BUSINESS_DATA), eq(PolicyTypes.FULL_DATA_FLAG), anyString())).thenAnswer(call ->
            List.of(call.<RowMapper<?>>getArgument(1).mapRow(row, 0)));

        var domainMemberPolicy = mock(DomainMemberPolicy.class);
        when(domainMemberPolicy.reservedPolicyIds("domain")).thenReturn(Set.of("dm-policy", "dm-mgmt-policy"));
        var directory = new MemberPermissionPolicyDirectory(db, domainMemberPolicy);
        assertEquals(List.of(new Policy("post", "Data", 2, true, "0")), directory.listPolicies("domain"));
        assertEquals(List.of(new RolePolicy("role", "post")), directory.listRolePolicies("domain"));
        assertEquals(List.of(new PolicyDataPermission("post", "Orders")), directory.listPolicyDataPermissions("domain"));
        assertEquals(List.of(new PolicyName("post", "Data")), directory.policyNamesInDomain("domain", Set.of("post")));
        var neighbor = new PolicyDataNeighbor("post", "Orders", "Data");
        assertEquals(List.of(neighbor), directory.policyDataNeighbors("domain", "post", true));
        assertEquals(List.of(neighbor), directory.policyDataNeighbors("domain", "Orders", false));

        var queries = inOrder(db);
        queries.verify(db).query(contains("FROM sys_post WHERE domain_id=?"), any(RowMapper.class), eq("domain"));
        queries.verify(db).query(contains("post.domain_id=role.domain_id\nWHERE role.domain_id=?"), any(RowMapper.class), eq("domain"));
        queries.verify(db).query(argThat((String sql) -> sql.contains("SELECT DISTINCT permission.post_id, permission.class_name")
            && sql.contains("WHERE post.domain_id=? AND post.post_type=? AND post.full_data IS DISTINCT FROM ? AND permission.class_name ~ '[^[:space:]]'")),
            any(RowMapper.class), eq("domain"), eq(PolicyTypes.BUSINESS_DATA), eq(PolicyTypes.FULL_DATA_FLAG));
        queries.verify(db).query(contains("WHERE domain_id=? AND id = ANY (?)"), any(RowMapper.class), eq("domain"), any(SqlArrayValue.class));
        queries.verify(db).query(contains("AND post.id=? AND scoped.type_id<>''"), any(RowMapper.class),
            eq(ID_PADDING), eq("domain"), eq(PolicyTypes.BUSINESS_DATA), eq(PolicyTypes.FULL_DATA_FLAG), eq("post"));
        queries.verify(db).query(contains("AND scoped.type_id=?"), any(RowMapper.class),
            eq(ID_PADDING), eq("domain"), eq(PolicyTypes.BUSINESS_DATA), eq(PolicyTypes.FULL_DATA_FLAG), eq("Orders"));
        queries.verifyNoMoreInteractions();
    }
}
