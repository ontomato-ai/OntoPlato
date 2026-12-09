package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.jdbc.core.JdbcTemplate;
import java.util.List;
import java.util.Map;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

class EpistemeHttpBoundaryTest {
    @Test void partialPassageReadersCannotDownloadTheWholeSource() throws Exception {
        var reads = mock(EpistemeReadService.class); var accessService = mock(QueryAccessService.class);
        var access = mock(QueryAccessService.Access.class); var jdbc = mock(JdbcTemplate.class);
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("reader", "test-domain"));
        when(accessService.access(any())).thenReturn(access);
        when(reads.one(access, "version", "v1")).thenReturn(JSONObject.of("document_id", "d1", "media_ref", "media", "filename", "source.txt"));
        when(reads.one(access, "document", "d1")).thenReturn(JSONObject.of("id", "d1"));
        when(reads.query(eq(access), eq("passage"), any(), eq(10000))).thenReturn(
            com.alibaba.fastjson2.JSONArray.of(JSONObject.of("id", "p1", "text", "Allowed")));
        when(jdbc.queryForList(anyString(), eq("v1"))).thenReturn(List.of(Map.of("id", "p1", "text", "Allowed"), Map.of("id", "p2", "text", "Restricted")));
        var controller = new EpistemeController(null, null, null, null, null, reads, accessService, null, jdbc, null, null);
        MockMvcBuilders.standaloneSetup(controller).build().perform(get("/episteme/files/v1"))
            .andExpect(status().isForbidden());
        verify(jdbc, never()).queryForObject(anyString(), eq(byte[].class), any());
    }

    @Test void nestedFiltersSurviveTheRealJacksonBoundary() throws Exception {
        var reads = mock(EpistemeReadService.class);
        var controller = new EpistemeController(null, null, null, null, null, reads, mock(QueryAccessService.class), null, null, null, null);
        when(reads.search(any(), any())).thenAnswer(call -> {
            JSONObject body = call.getArgument(1);
            assertEquals("pump", body.getString("query"));
            assertEquals("P-100", body.getJSONArray("object_ids").getString(0));
            assertEquals("active", body.getJSONObject("filters").getString("state"));
            return new com.alibaba.fastjson2.JSONArray();
        });
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        mvc.perform(post("/episteme/search").contentType(MediaType.APPLICATION_JSON)
            .content("{\"query\":\"pump\",\"object_ids\":[\"P-100\"],\"filters\":{\"state\":\"active\"}}"))
            .andExpect(status().isOk());
        verify(reads).search(any(), any());
    }

    @Test void controllerReturnsCodeAndLocalizedMessageOnOwnerRefusal() throws Exception {
        var reads = mock(EpistemeReadService.class);
        var controller = new EpistemeController(null, null, null, null, null, reads, mock(QueryAccessService.class), null, null, null, null);
        when(reads.search(any(), any())).thenThrow(EpistemeMessages.refusal("zh-CN", "EPISTEME_SEARCH_INVALID"));
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        mvc.perform(post("/episteme/search").contentType(MediaType.APPLICATION_JSON)
            .header("Accept-Language", "zh-CN")
            .content("{\"query\":\"\"}"))
            .andExpect(status().isUnprocessableEntity())
            .andExpect(jsonPath("$.success").value(false))
            .andExpect(jsonPath("$.code").value("EPISTEME_SEARCH_INVALID"))
            .andExpect(jsonPath("$.message").value("知识库检索参数无效"));
    }
}
