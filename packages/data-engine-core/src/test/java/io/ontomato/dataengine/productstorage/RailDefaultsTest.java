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
import java.util.Map;
import java.util.Set;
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
                new Item(APPLICATION, "browser"), new Item(APPLICATION, "episteme"),
                new Item(APPLICATION, "taxis"), new Item(APPLICATION, "app-datagov-workbench"),
                new Item(AGENT, regular),
                new Item(AGENT, governance)), defaults.effective("d1"));
    }

    @Test
    void savedEmptyListDoesNotReadFactoryDefaults() {
        when(jdbc.queryForList(anyString(), eq(String.class), eq("d1"))).thenReturn(List.of("[]"));
        assertEquals(List.of(), defaults.effective("d1"));
        verifyNoInteractions(products);
    }

    @Test
    void aReleaseKeepsBuiltinsTheTargetHasMapsPresetsByIdentityAndReportsTheRest() {
        String sourceAnalyst = "11111111-1111-4111-8111-111111111111";
        String sourceWriter = "22222222-2222-4222-8222-222222222222";
        String sourceCustom = "33333333-3333-4333-8333-333333333333";
        String targetAnalyst = "44444444-4444-4444-8444-444444444444";
        var items = List.of(new Item(APPLICATION, "dashboards"), new Item(APPLICATION, "retired"),
                new Item(APPLICATION, "app-private"), new Item(AGENT, sourceAnalyst), new Item(AGENT, sourceWriter),
                new Item(AGENT, sourceCustom));
        var release = RailDefaults.release(items, Set.of("dashboards", "retired"),
                Map.of(sourceAnalyst, "analysis", sourceWriter, "writer"), Set.of("dashboards"), Map.of("analysis", targetAnalyst));
        assertEquals(List.of(new Item(APPLICATION, "dashboards"), new Item(AGENT, targetAnalyst)), release.items());
        assertEquals(List.of(new RailDefaults.Skipped(new Item(APPLICATION, "retired"), true),
                new RailDefaults.Skipped(new Item(APPLICATION, "app-private"), false),
                new RailDefaults.Skipped(new Item(AGENT, sourceWriter), true),
                new RailDefaults.Skipped(new Item(AGENT, sourceCustom), false)), release.skipped());
    }

    private static StoredRecord preset(String id, String kind) {
        return new StoredRecord("d1", Kind.AGENT, id, null, kind, "ACTIVE", 1, null, null, null,
                JsonMapper.builder().build().createObjectNode().put("kind", kind), List.of());
    }
}
