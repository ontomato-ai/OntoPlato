package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.RailDefaults.AGENT;
import static io.ontomato.dataengine.productstorage.RailDefaults.APPLICATION;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.json.JsonMapper;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.StoredRecord;
import io.ontomato.dataengine.productstorage.RailDefaults.Item;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class RailDefaultsTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final GovernedProductStore products = mock(GovernedProductStore.class);
    private final RailDefaults defaults = new RailDefaults(jdbc, products, mock(PresetAgentCatalog.class));

    @Test
    void factoryDefaultsResolveOnlyTheSelectedPresetIdentitiesInTheCurrentDomain() {
        String regular = "8f030a55-9030-4a0b-85fc-c5e49f034c34";
        String governance = "ebdbcc96-55c9-402c-81c1-f3977f24ce2d";
        when(jdbc.queryForList(anyString(), eq(String.class), eq("d1"))).thenReturn(List.of());
        when(products.presetAgents("d1", List.of("regular", "analysis", "knowledge-governance")))
                .thenReturn(List.of(preset(governance, "knowledge-governance"), preset(regular, "regular")));
        assertEquals(List.of(new Item(APPLICATION, "dashboards"), new Item(APPLICATION, "schedules"),
                new Item(APPLICATION, "browser"), new Item(APPLICATION, "episteme"), new Item(AGENT, regular),
                new Item(AGENT, governance)), defaults.effective("d1"));
    }

    @Test
    void savedEmptyListDoesNotReadFactoryDefaults() {
        when(jdbc.queryForList(anyString(), eq(String.class), eq("d1"))).thenReturn(List.of("[]"));
        assertEquals(List.of(), defaults.effective("d1"));
        verifyNoInteractions(products);
    }

    private static StoredRecord preset(String id, String kind) {
        return new StoredRecord("d1", Kind.AGENT, id, null, kind, "ACTIVE", 1, null, null, null,
                JsonMapper.builder().build().createObjectNode().put("kind", kind), List.of());
    }
}
