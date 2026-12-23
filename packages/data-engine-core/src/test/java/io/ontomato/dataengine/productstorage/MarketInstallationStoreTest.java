package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.ExecutionEngineAgentUsage;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import java.sql.ResultSet;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class MarketInstallationStoreTest {
    @Test
    void onlyAnInstallationThatOwnsTheProductCanWriteIt() {
        var store = mock(MarketInstallationStore.class, CALLS_REAL_METHODS);
        var own = UUID.randomUUID();
        var other = UUID.randomUUID();
        doReturn(List.of(new Installation(own, "domain", null))).when(store).findByProduct("domain", "PANEL", "p1");

        assertEquals("MARKET_INSTALLATION_MANAGED", assertThrows(PlatformRefusalException.class,
                () -> store.requireProductWrite("domain", "PANEL", "p1", null)).code());
        assertThrows(PlatformRefusalException.class, () -> store.requireProductWrite("domain", "PANEL", "p1", other));
        assertDoesNotThrow(() -> store.requireProductWrite("domain", "PANEL", "p1", own));
    }

    @Test
    void onlyAnInstallationCanAuthorUnmappedInputs() throws Exception {
        var store = mock(MarketInstallationStore.class, CALLS_REAL_METHODS);
        var json = new ObjectMapper();
        var disabled = json.readTree("""
                {
                  "operations": {"save": {"unmappedInput": "customer"}},
                  "marketInputNames": {"customer": {"title": "Customer"}}
                }
                """);
        assertEquals("MARKET_INPUT_OWNER_REQUIRED", assertThrows(PlatformRefusalException.class,
                () -> store.requireInputDeclarationWrite(disabled, null, false)).code());
        assertDoesNotThrow(() -> store.requireInputDeclarationWrite(disabled, null, true));
        assertDoesNotThrow(() -> store.requireInputDeclarationWrite(disabled, disabled, false));
    }

    @Test
    void findAgentsUsingExecutionEngineQueriesAgentsWithDomainNameFallback() throws Exception {
        var db = mock(JdbcTemplate.class);
        var store = new MarketInstallationStore(db, new ObjectMapper());
        var sqlCaptor = ArgumentCaptor.forClass(String.class);
        @SuppressWarnings("unchecked")
        ArgumentCaptor<RowMapper<ExecutionEngineAgentUsage>> mapperCaptor = ArgumentCaptor.forClass(RowMapper.class);
        when(db.query(sqlCaptor.capture(), mapperCaptor.capture(), eq("custom-engine"))).thenReturn(List.of());

        store.findAgentsUsingExecutionEngine("custom-engine");

        var sql = sqlCaptor.getValue();
        assertEquals(true, sql.contains("governed_product_object"));
        assertEquals(true, sql.contains("LEFT JOIN sys_domain"));
        assertEquals(true, sql.contains("o.kind = 'AGENT'"));
        assertEquals(true, sql.contains("o.definition->>'engine' = ?"));

        var rs = mock(ResultSet.class);
        when(rs.getString("domain_id")).thenReturn("dom-1");
        when(rs.getString("domain_name")).thenReturn("Operations");
        when(rs.getString("agent_id")).thenReturn("agent-1");
        when(rs.getString("agent_name")).thenReturn("Ops Copilot");
        var mapped = mapperCaptor.getValue().mapRow(rs, 0);
        assertEquals(new ExecutionEngineAgentUsage("dom-1", "Operations", "agent-1", "Ops Copilot"), mapped);
    }
}
