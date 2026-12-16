package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;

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
}
