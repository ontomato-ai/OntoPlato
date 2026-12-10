package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

class PresetAgentCatalogTest {
    @Test
    void packagedPresetsMatchTheirStoredDefinitions() throws Exception {
        var presets = new PresetAgentCatalog(new ObjectMapper()).presets();
        assertTrue(presets.stream().anyMatch(preset -> preset.kind().equals("regular")));
        for (var preset : presets) {
            assertEquals(preset.kind(), preset.definition().get("kind").textValue());
            assertEquals(preset.name(), preset.definition().get("name").textValue());
            assertEquals(preset.sortOrder(), preset.definition().get("sortOrder").intValue());
            assertEquals(preset.applicationId(), preset.definition().get("applicationId").textValue());
            assertNotNull(preset.references());
        }
    }
}
