package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.SimpleTransactionStatus;

class EpistemeRefusalAndUpdatedAtTest {

    private static Action nativeAction(String domain, String operation) {
        var function = new Function();
        function.setSourceArtifact(JSONObject.of("kind", "episteme-native", "version", 1, "operation", operation));
        var action = new Action();
        action.setId(EpistemeActions.actionId(domain, operation));
        action.setDomainId(domain);
        action.setOrigin(Action.ORIGIN_SYSTEM);
        action.setFunction(function);
        return action;
    }

    private static PlatformTransactionManager noopTransactions() {
        var manager = mock(PlatformTransactionManager.class);
        when(manager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        doNothing().when(manager).commit(any(TransactionStatus.class));
        doNothing().when(manager).rollback(any(TransactionStatus.class));
        return manager;
    }

    private static User user() {
        return new QueryAccessService.GrantUser("tester", "domain-a");
    }

    @Test void documentSchemaIncludesUpdatedAtColumnAndLabel() {
        assertTrue(EpistemeSchema.TABLES.get("episteme_document").containsKey("updated_at"));
        assertEquals("更新时间", EpistemeLabels.field("updated_at"));
    }

    @Test void publishRefusesUnindexedVersionWithCodeLocalizedByLanguage() {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var actions = new EpistemeActions(
                jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), authority, mock(EpistemeReadService.class), mock(EpistemeExtraction.class));

        when(jdbc.queryForList(contains("episteme_receipt"), anyString())).thenReturn(List.of());
        when(jdbc.queryForMap(contains("episteme_document"), eq("doc-1")))
                .thenReturn(Map.of("id", "doc-1", "state", "draft", "revision", 0));
        when(jdbc.queryForList(contains("episteme_version"), eq("ver-1")))
                .thenReturn(List.of(Map.of("id", "ver-1", "document_id", "doc-1", "processing_state", "registered", "parse_revision", 0)));

        var params = JSONObject.of(
                "document_id", "doc-1",
                "idempotency_key", "key-zh",
                "payload", JSONObject.of("document_id", "doc-1", "version_id", "ver-1", "revision", 0).toJSONString());
        var zh = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "publish"), params, "zh-CN", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("EPISTEME_VERSION_NOT_READY", zh.code());
        assertEquals("该版本尚未处理完成，暂不能发布", zh.getMessage());

        var en = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "publish"), params, "en", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("EPISTEME_VERSION_NOT_READY", en.code());
        assertTrue(en.getMessage().toLowerCase().contains("not finished processing"));
    }

    @Test void publishAndUpdateDocumentRefuseStaleRevisionWithCodeAndWriteUpdatedAt() {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var actions = new EpistemeActions(
                jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), authority, mock(EpistemeReadService.class), mock(EpistemeExtraction.class));

        when(jdbc.queryForList(contains("episteme_receipt"), anyString())).thenReturn(List.of());
        when(jdbc.queryForMap(contains("episteme_document"), eq("doc-1")))
                .thenReturn(Map.of("id", "doc-1", "state", "draft", "revision", 2));
        when(jdbc.queryForList(contains("episteme_version"), eq("ver-1")))
                .thenReturn(List.of(Map.of("id", "ver-1", "document_id", "doc-1", "processing_state", "indexed", "parse_revision", 1)));
        when(jdbc.update(contains("UPDATE"), any(Object[].class))).thenReturn(0);

        var params = JSONObject.of(
                "document_id", "doc-1",
                "idempotency_key", "key-rev",
                "payload", JSONObject.of("document_id", "doc-1", "version_id", "ver-1", "revision", 0).toJSONString());
        var refusal = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "publish"), params, "zh-CN", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("EPISTEME_DOCUMENT_REVISION_CHANGED", refusal.code());
        assertEquals("文档已被更新，请刷新后重试", refusal.getMessage());

        var sqlCaptor = ArgumentCaptor.forClass(String.class);
        verify(jdbc).update(sqlCaptor.capture(), any(Object[].class));
        assertTrue(sqlCaptor.getValue().contains("\"updated_at\"=?"));
    }

    @Test void registerSetsUpdatedAtOnNewDocumentAndBumpsUpdatedAtOnNewVersion() {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var actions = new EpistemeActions(
                jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), authority, mock(EpistemeReadService.class), mock(EpistemeExtraction.class));

        when(jdbc.queryForList(contains("episteme_receipt"), anyString())).thenReturn(List.of());
        when(jdbc.queryForList(contains("episteme_space"), eq("space-1")))
                .thenReturn(List.of(Map.of("id", "space-1", "labels", "[]")));
        when(jdbc.queryForList(contains("episteme_document"), eq("doc-existing")))
                .thenReturn(List.of(Map.of("id", "doc-existing", "space_id", "space-1")));
        when(jdbc.queryForList(contains("episteme_version"), eq("doc-existing"), anyString())).thenReturn(List.of());
        when(jdbc.queryForObject(contains("MAX(version_no)"), eq(Integer.class), eq("doc-existing"))).thenReturn(2);

        String bytes = Base64.getEncoder().encodeToString("hello".getBytes());
        var params = JSONObject.of(
                "document_id", "",
                "idempotency_key", "key-new-ver",
                "payload", JSONObject.of(
                        "space_id", "space-1",
                        "document_id", "doc-existing",
                        "title", "Doc",
                        "filename", "v2.md",
                        "bytes", bytes).toJSONString());
        actions.executeAdmitted(nativeAction("domain-a", "register"), params, "zh-CN", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone());

        verify(jdbc).update(contains("SET \"updated_at\"=? WHERE id=?"), anyString(), eq("doc-existing"));
    }
}
