package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONArray;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.concurrent.atomic.AtomicBoolean;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.SimpleTransactionStatus;

class EpistemeVisionTest {
    @Test void selectsOnlyDeclaredVisualChatModels() {
        var options = JSONObject.of("defaultModel", "text", "models", JSONArray.of(
            JSONObject.of("name", "text", "type", "chat", "vision", false),
            JSONObject.of("name", "visual", "type", "chat", "vision", true),
            JSONObject.of("name", "embed", "type", "embedding", "vision", true)));
        assertNull(EpistemeVision.selectModel(options, false));
        options.put("defaultModel", "visual");
        assertEquals("visual", EpistemeVision.selectModel(options, false));
        assertNull(EpistemeVision.selectModel(options, true));
        options.put("knowledgeVisionModel", "visual");
        assertEquals("visual", EpistemeVision.selectModel(options, true));
        options.put("knowledgeVisionModel", "embed");
        assertNull(EpistemeVision.selectModel(options, true));
    }

    @Test void callsVisualModelWithoutHoldingTheWriteTransaction() throws Exception {
        var user = new QueryAccessService.GrantUser("user", "domain");
        var access = new QueryAccessService.Access(user, new UserDataPermission(), null, null, null);
        var authority = mock(EpistemeAuthority.class);
        when(authority.access(user)).thenReturn(access);
        var reads = mock(EpistemeReadService.class);
        var spaces = mock(EpistemeSpaceAccess.class);
        when(reads.one(access, "document", "doc")).thenReturn(JSONObject.of("id", "doc"));
        when(reads.one(access, "version", "ver")).thenReturn(JSONObject.of("id", "ver", "document_id", "doc", "processing_state", "indexed", "parse_revision", 1));
        when(reads.query(eq(access), eq("passage"), any(), eq(10000))).thenReturn(JSONArray.of(
            JSONObject.of("id", "p", "image_ref", "image", "image_mime", "image/png", "text", "[Image]", "description_state", "pending", "location", "{\"kind\":\"media\",\"track\":\"video\"}")));
        var active = new AtomicBoolean();
        var transactions = mock(PlatformTransactionManager.class);
        when(transactions.getTransaction(any())).thenAnswer(call -> { active.set(true); return new SimpleTransactionStatus(); });
        doAnswer(call -> { active.set(false); return null; }).when(transactions).commit(any(TransactionStatus.class));
        var runtime = mock(AgentRuntimeClient.class);
        when(runtime.json(eq("domain"), eq("run"), eq("/v1/models/options"), eq("GET"), isNull(), isNull()))
            .thenReturn(JSONObject.of("knowledgeVisionModel", "visual", "models", JSONArray.of(JSONObject.of("name", "visual", "type", "chat", "vision", true))));
        when(runtime.json(eq("domain"), eq("run"), eq("/v1/models/chat"), eq("POST"), any(), isNull()))
            .thenAnswer(call -> { assertFalse(active.get()); return JSONObject.of("content", "A blue square."); });
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForObject(anyString(), eq(byte[].class), eq("image"))).thenReturn(new byte[]{1});
        var vision = new EpistemeVision(authority, spaces, reads, runtime, jdbc, transactions);
        vision.enrich(user, JSONObject.of("document_id", "doc", "version_id", "ver", "run_ref", "run"));
        verify(spaces, times(2)).requireDocumentWrite(user, "doc");
        verify(reads).indexVersion(access, "doc", "ver");
        verify(jdbc).update(contains("description_state='generated'"), eq("A blue square."), eq("A blue square."), anyString(), eq("p"));
        assertFalse(active.get());
    }
}
