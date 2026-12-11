package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.json.JsonMapper;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

class ApplicationPanelUseSerializationTest {
    private static final ApplicationPanelUse LIST = new ApplicationPanelUse(
        "list", "list", "demo-list", "/demo", null, Map.of("en", "Items"));
    private static final ApplicationPanelUse DETAIL = new ApplicationPanelUse(
        "detail", "detail", "demo-detail", "/demo/detail", null, Map.of("en", "Item"),
        null, null, null, null, null, null, false, "list");

    @RestController
    static class CatalogController {
        @GetMapping("/catalog")
        public Map<String, Object> catalog() {
            return Map.of("panelUses", List.of(LIST, DETAIL));
        }
    }

    @Test
    void httpCatalogPreservesDeclaredDetailOwnerWithoutExposingDerivedBeanProperties() throws Exception {
        var mapper = JsonMapper.builder().build();
        var mvc = MockMvcBuilders.standaloneSetup(new CatalogController())
            .setMessageConverters(new MappingJackson2HttpMessageConverter(mapper)).build();
        var response = mvc.perform(get("/catalog")).andExpect(status().isOk()).andReturn();
        var entries = mapper.readTree(response.getResponse().getContentAsString()).get("panelUses");
        assertFalse(entries.get(0).has("detailEntry"));
        assertFalse(entries.get(1).has("detailEntry"));
        assertEquals("list", entries.get(1).get("detailOf").asText());
        assertFalse(LIST.hasDetailOf());
        assertTrue(DETAIL.hasDetailOf());
        assertEquals("list", DETAIL.authorizationUseId());
    }

    @Test
    void persistedEntriesDoNotAcquireDerivedDetailProperties() {
        var entries = JSON.parseArray(JSON.toJSONString(List.of(LIST, DETAIL)));
        assertFalse(entries.getJSONObject(0).containsKey("detailEntry"));
        assertFalse(entries.getJSONObject(1).containsKey("detailEntry"));
        assertEquals("list", entries.getJSONObject(1).getString("detailOf"));
    }
}
