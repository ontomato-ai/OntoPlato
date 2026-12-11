package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.PreparedStatementCreator;
import org.springframework.jdbc.core.RowMapper;

class GovernedProductStoreTest {
    @Test
    void allDomainsListUsesTheReferenceFilterAndOptionalLimit() throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var store = new GovernedProductStore(jdbc, new ObjectMapper());
        var connection = mock(Connection.class);
        var statement = mock(PreparedStatement.class);
        var statements = new ArrayList<String>();
        when(connection.prepareStatement(anyString())).thenAnswer(call -> {
            statements.add(call.getArgument(0));
            return statement;
        });
        when(jdbc.query(any(PreparedStatementCreator.class), any(RowMapper.class))).thenAnswer(call -> {
            call.<PreparedStatementCreator>getArgument(0).createPreparedStatement(connection);
            var mapper = call.<RowMapper<?>>getArgument(1);
            if (statements.getLast().contains("count(*)")) {
                var count = mock(ResultSet.class);
                var metadata = mock(ResultSetMetaData.class);
                when(count.getMetaData()).thenReturn(metadata);
                when(metadata.getColumnCount()).thenReturn(1);
                when(count.getLong(1)).thenReturn(2L);
                return List.of(mapper.mapRow(count, 0));
            }
            var rs = mock(ResultSet.class);
            when(rs.getString("domain_id")).thenReturn("alpha");
            when(rs.getString("kind")).thenReturn("PROJECTION");
            when(rs.getString("id")).thenReturn("same-id");
            when(rs.getObject(anyString(), eq(OffsetDateTime.class))).thenReturn(OffsetDateTime.parse("2026-12-01T00:00:00Z"));
            return List.of(mapper.mapRow(rs, 0));
        });
        var filter = new TargetFilter(TargetKind.COMPONENT, List.of("sdk/component"), "projection.component");
        var result = store.list(new ListInput("ignored", true, Kind.PROJECTION, null, null,
                filter, false, false, 1));

        assertEquals(2, result.total());
        assertEquals(1, result.items().size());
        assertEquals("alpha", result.items().getFirst().domainId());
        assertTrue(statements.stream().allMatch(sql -> sql.contains("r.target_kind = ?")
                && sql.contains("r.target_id IN (?)") && sql.contains("r.usage = ?")));
        assertFalse(statements.stream().anyMatch(sql -> sql.contains("o.domain_id = ?")));
        assertTrue(statements.getLast().contains("ORDER BY o.domain_id ASC, o.id ASC LIMIT ?"));
    }
}
