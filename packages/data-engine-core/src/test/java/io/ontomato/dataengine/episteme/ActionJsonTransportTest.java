package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.ActionJsonRequestConfiguration.ActionRequestConverter;
import io.ontomato.dataengine.controller.ActionController;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.multipart.MultipartFile;

class ActionJsonTransportTest {
    @Test void largeJsonParametersDelegateToTheExistingActionEntryWithTheSameRequest() throws Exception {
        var captured = new AtomicReference<JSONObject>();
        var request = new AtomicReference<HttpServletRequest>();
        var controller = new ActionController(mock(AgentExecutionScope.class)) {
            @Override public JSONObject execute(String lang, HttpServletRequest req, String id, String parameters,
                    String fileMap, List<MultipartFile> files) {
                assertEquals("register-action", id);
                assertEquals("zh-CN", lang);
                assertEquals("test-session", req.getHeader("tk"));
                assertNull(fileMap);
                assertNull(files);
                captured.set(JSONObject.parseObject(parameters));
                request.set(req);
                return JSONObject.of("success", true);
            }
        };
        String large = "A".repeat(21 * 1024 * 1024);
        var body = JSONObject.of("id", "register-action", "param", JSONObject.of(
                "payload", JSONObject.of("bytes", large).toJSONString(com.alibaba.fastjson2.JSONWriter.Feature.LargeObject), "idempotency_key", "request-1",
                "nested", List.of(JSONObject.of("value", 1)), "objectKey", null));
        MockMvcBuilders.standaloneSetup(controller).setMessageConverters(new ActionRequestConverter(new ObjectMapper()), new MappingJackson2HttpMessageConverter())
            .build().perform(post("/action/execute").header("Accept-Language", "zh-CN").header("tk", "test-session")
                .contentType(MediaType.APPLICATION_JSON).content(body.toJSONString(
                        com.alibaba.fastjson2.JSONWriter.Feature.LargeObject,
                        com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue)))
            .andExpect(status().isOk());
        assertNotNull(request.get());
        assertEquals(large, captured.get().getJSONObject("payload").getString("bytes"));
        assertEquals(1, captured.get().getJSONArray("nested").getJSONObject(0).getIntValue("value"));
        assertEquals("request-1", captured.get().getString("idempotency_key"));
        assertTrue(captured.get().containsKey("objectKey"));
        assertNull(captured.get().get("objectKey"));
    }

    @Test void delegatedAuthorizationRefusalsRemainForbidden() throws Exception {
        var controller = new ActionController(mock(AgentExecutionScope.class)) {
            @Override public JSONObject execute(String lang, HttpServletRequest req, String id, String parameters,
                    String fileMap, List<MultipartFile> files) {
                throw new ActionAuthorization.Denied("ACTION_FORBIDDEN", "Action access denied");
            }
        };
        var mvc = MockMvcBuilders.standaloneSetup(controller)
            .setMessageConverters(new ActionRequestConverter(new ObjectMapper()), new MappingJackson2HttpMessageConverter()).build();
        mvc.perform(post("/action/execute").header("Accept-Language", "en")
            .contentType(MediaType.APPLICATION_JSON).content("{\"id\":\"action\",\"param\":{}}"))
            .andExpect(status().isForbidden());
        mvc.perform(post("/action/execute").header("Accept-Language", "en")
            .contentType(MediaType.APPLICATION_JSON).content("{\"id\":\"action\",\"param\":[]}"))
            .andExpect(status().isBadRequest());
    }
}
