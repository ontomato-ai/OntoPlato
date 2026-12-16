package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.*;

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
}
