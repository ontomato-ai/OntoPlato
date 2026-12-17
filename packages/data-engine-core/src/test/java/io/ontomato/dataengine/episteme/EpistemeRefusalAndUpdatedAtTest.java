package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import jakarta.servlet.http.HttpServletRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.SimpleTransactionStatus;

class EpistemeRefusalAndUpdatedAtTest {

    private static final List<String> LOCALES = List.of("ar", "de", "en", "fr", "it", "ja", "zh-CN", "zh-TW");
    private static final List<String> JAVA_ERROR_CODES = List.of(
            "EPISTEME_FILE_TOO_LARGE",
            "EPISTEME_INVALID_DATE_RANGE",
            "EPISTEME_VERSION_NOT_READY",
            "EPISTEME_VERSION_FAILED",
            "EPISTEME_DOCUMENT_REVISION_CHANGED",
            "EPISTEME_PROCESSING_FAILED");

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

    private static Map<String, String> loadPack(String locale) throws Exception {
        var entries = JSONArray.parseArray(Files.readString(Path.of("conf-defaults/lang/" + locale + ".json")));
        var result = new LinkedHashMap<String, String>();
        for (Object item : entries) {
            var entry = (JSONObject) item;
            result.put(entry.getString("key"), entry.getString("value"));
        }
        return result;
    }

    private static LangService packLangService() throws Exception {
        var packs = new LinkedHashMap<String, Map<String, String>>();
        for (String locale : LOCALES) packs.put(locale, loadPack(locale));
        return (lang, key) -> {
            var pack = packs.get(lang);
            if (pack != null && pack.containsKey(key)) return pack.get(key);
            if (lang != null && lang.startsWith("zh")) {
                var zh = packs.get("zh-CN");
                if (zh != null && zh.containsKey(key)) return zh.get(key);
            }
            return packs.get("en").getOrDefault(key, key);
        };
    }

    @Test void documentAndVersionSchemaIncludeUpdatedAtAndProcessingErrorCode() {
        assertTrue(EpistemeSchema.TABLES.get("episteme_document").containsKey("updated_at"));
        assertTrue(EpistemeSchema.TABLES.get("episteme_version").containsKey("processing_error_code"));
        assertEquals("更新时间", EpistemeLabels.field("updated_at"));
        assertEquals("处理失败码", EpistemeLabels.field("processing_error_code"));
    }

    @Test void allEightLanguagePacksContainJavaEpistemeErrorsAndDistinguishTraditionalChinese() throws Exception {
        for (String locale : LOCALES) {
            var pack = loadPack(locale);
            for (String code : JAVA_ERROR_CODES) {
                String value = pack.get("Episteme.errors." + code);
                assertNotNull(value, locale + " missing Episteme.errors." + code);
                assertFalse(value.isBlank(), locale + " blank Episteme.errors." + code);
            }
        }
        var zhCn = loadPack("zh-CN");
        var zhTw = loadPack("zh-TW");
        assertNotEquals(
                zhCn.get("Episteme.errors.EPISTEME_FILE_TOO_LARGE"),
                zhTw.get("Episteme.errors.EPISTEME_FILE_TOO_LARGE"));
    }

    @Test void editedSourcesRejectStalePublicationOrNewerDraftBeforeStoringBytes() {
        for (int conflict = 0; conflict < 3; conflict++) {
            var jdbc = mock(JdbcTemplate.class);
            var actions = new EpistemeActions(jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), mock(EpistemeAuthority.class), mock(EpistemeReadService.class), mock(EpistemeExtraction.class));
            actions.setLangService((language, key) -> key);
            when(jdbc.queryForList(contains("episteme_space"), eq("space"))).thenReturn(List.of(Map.of("scope_type", "personal")));
            when(jdbc.queryForList(contains("SELECT * FROM"), eq("doc"))).thenReturn(List.of(Map.of(
                "revision", conflict == 0 ? 4 : 3, "current_version_id", conflict == 1 ? "v2" : "v1", "space_id", "space", "state", "active")));
            when(jdbc.queryForList(contains("ORDER BY version_no"), eq("doc"))).thenReturn(List.of(Map.of("id", conflict == 2 ? "v2" : "v1")));
            var body = JSONObject.of("space_id", "space", "document_id", "doc", "filename", "guide.md", "title", "Guide",
                "bytes", Base64.getEncoder().encodeToString("new source".getBytes()), "edited_from_version_id", "v1",
                "expected_document_revision", 3, "expected_current_version_id", "v1");
            var params = JSONObject.of("document_id", "doc", "idempotency_key", "edit", "payload", body.toJSONString());
            var refusal = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(nativeAction("domain-a", "register"), params,
                "en", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
            assertEquals("EPISTEME_DOCUMENT_REVISION_CHANGED", refusal.code());
            verify(jdbc, never()).update(contains("INSERT INTO"), any(Object[].class));
        }
    }

    @Test void publishRefusesProcessingAndFailedVersionsWithLangServiceMessages() throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var actions = new EpistemeActions(
                jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), authority, mock(EpistemeReadService.class), mock(EpistemeExtraction.class));
        actions.setLangService(packLangService());

        when(jdbc.queryForList(contains("episteme_receipt"), anyString())).thenReturn(List.of());
        when(jdbc.queryForMap(contains("episteme_document"), eq("doc-1")))
                .thenReturn(Map.of("id", "doc-1", "state", "draft", "revision", 0));
        when(jdbc.queryForList(contains("episteme_version"), eq("ver-processing")))
                .thenReturn(List.of(Map.of("id", "ver-processing", "document_id", "doc-1", "processing_state", "registered", "parse_revision", 0)));
        when(jdbc.queryForList(contains("episteme_version"), eq("ver-failed")))
                .thenReturn(List.of(Map.of("id", "ver-failed", "document_id", "doc-1", "processing_state", "failed", "parse_revision", 0)));

        var processingParams = JSONObject.of(
                "document_id", "doc-1",
                "idempotency_key", "key-processing",
                "payload", JSONObject.of("document_id", "doc-1", "version_id", "ver-processing", "revision", 0).toJSONString());
        var zhProcessing = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "publish"), processingParams, "zh-CN", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("EPISTEME_VERSION_NOT_READY", zhProcessing.code());
        assertEquals("该版本尚未处理完成，暂不能发布", zhProcessing.getMessage());

        var enProcessing = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "publish"), processingParams, "en", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("EPISTEME_VERSION_NOT_READY", enProcessing.code());
        assertEquals("This version has not finished processing and cannot be published yet", enProcessing.getMessage());

        var failedParams = JSONObject.of(
                "document_id", "doc-1",
                "idempotency_key", "key-failed",
                "payload", JSONObject.of("document_id", "doc-1", "version_id", "ver-failed", "revision", 0).toJSONString());
        var twFailed = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "publish"), failedParams, "zh-TW", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("EPISTEME_VERSION_FAILED", twFailed.code());
        assertEquals("該版本處理失敗，無法發布", twFailed.getMessage());
    }

    @Test void offlineDocumentCannotBeRepublishedOrReceiveNewVersionsImplicitly() throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var actions = new EpistemeActions(jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
            mock(AdminService.class), mock(EpistemeAuthority.class), mock(EpistemeReadService.class), mock(EpistemeExtraction.class));
        actions.setLangService(packLangService());
        when(jdbc.queryForList(contains("episteme_receipt"), anyString())).thenReturn(List.of());
        when(jdbc.queryForMap(contains("episteme_document"), eq("doc-1")))
            .thenReturn(Map.of("id", "doc-1", "state", "offline", "revision", 2));
        var payload = JSONObject.of("document_id", "doc-1", "version_id", "v1", "revision", 2);
        var params = JSONObject.of("idempotency_key", "publish-offline", "payload", payload.toJSONString());
        var refusal = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(nativeAction("domain-a", "publish"), params,
            "zh-CN", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("EPISTEME_DOCUMENT_OFFLINE", refusal.code());
        verify(jdbc, never()).update(contains("SET state="), any(Object[].class));
        when(jdbc.queryForList(contains("episteme_space"), eq("space-1"))).thenReturn(List.of(Map.of("id", "space-1")));
        when(jdbc.queryForList(contains("episteme_document"), eq("doc-1"))).thenReturn(List.of(Map.of("id", "doc-1", "space_id", "space-1", "state", "offline")));
        payload = JSONObject.of("space_id", "space-1", "document_id", "doc-1", "title", "Manual", "filename", "manual.txt", "bytes", Base64.getEncoder().encodeToString("source".getBytes()));
        var upload = JSONObject.of("idempotency_key", "register-offline", "payload", payload.toJSONString());
        assertEquals("EPISTEME_DOCUMENT_OFFLINE", assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(nativeAction("domain-a", "register"), upload,
            "en", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone())).code());
    }

    @Test void publishRefusesStaleRevisionWithCodeAndWritesUpdatedAt() throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var actions = new EpistemeActions(
                jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), authority, mock(EpistemeReadService.class), mock(EpistemeExtraction.class));
        actions.setLangService(packLangService());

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

    @Test void registerBumpsUpdatedAtOnNewVersion() throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var actions = new EpistemeActions(
                jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), authority, mock(EpistemeReadService.class), mock(EpistemeExtraction.class));
        actions.setLangService(packLangService());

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

    @Test void ingestionFailureRecordsVersionFailedStateAndCodeWhilePreservingOriginalException() {
        var jdbc = mock(JdbcTemplate.class);
        var authority = mock(EpistemeAuthority.class);
        var parser = mock(EpistemeParser.class);
        var reads = mock(EpistemeReadService.class);
        when(reads.one(any(), eq("version"), eq("ver-1"))).thenReturn(JSONObject.of("parse_revision", 0));
        var actions = new EpistemeActions(
                jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                mock(AdminService.class), authority, reads, mock(EpistemeExtraction.class));
        actions.setParser(parser);

        when(jdbc.queryForList(contains("episteme_receipt"), anyString())).thenReturn(List.of());
        when(jdbc.queryForList(contains("episteme_version"), eq("ver-1"), eq("doc-1")))
                .thenReturn(List.of(Map.of("id", "ver-1", "document_id", "doc-1", "parse_revision", 0, "processing_state", "registered")));

        // 1. Coded parser refusal propagates as OwnerRefusal and stores PARSER_FORMAT_UNSUPPORTED.
        doThrow(new OwnerRefusal("PARSER_FORMAT_UNSUPPORTED", "暂不支持解析该文件格式"))
                .when(parser).populate(any(), any(), eq("zh-CN"));
        var parseParams = JSONObject.of(
                "document_id", "doc-1",
                "idempotency_key", "key-parse-refusal",
                "payload", JSONObject.of("document_id", "doc-1", "version_id", "ver-1", "parse_revision", 1, "parse_source", true).toJSONString());
        var refusal = assertThrows(OwnerRefusal.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "submit-parsed"), parseParams, "zh-CN", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("PARSER_FORMAT_UNSUPPORTED", refusal.code());
        assertEquals("暂不支持解析该文件格式", refusal.getMessage());
        verify(jdbc).update(contains("SET processing_state='failed',processing_error_code=?"), eq("PARSER_FORMAT_UNSUPPORTED"), eq("ver-1"), eq("doc-1"));

        // 2. Uncoded execution failure propagates as IllegalStateException (not wrapped in OwnerRefusal) and stores EPISTEME_PROCESSING_FAILED.
        doThrow(new IllegalStateException("Document parser unavailable"))
                .when(parser).populate(any(), any(), eq("en"));
        var execFailure = assertThrows(IllegalStateException.class, () -> actions.executeAdmitted(
                nativeAction("domain-a", "submit-parsed"), parseParams, "en", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone()));
        assertEquals("Document parser unavailable", execFailure.getMessage());
        verify(jdbc).update(contains("SET processing_state='failed',processing_error_code=?"), eq("EPISTEME_PROCESSING_FAILED"), eq("ver-1"), eq("doc-1"));
    }

    @Test void retryReusesEvidenceAndRestoresParsedStateWithoutDowngradingIndexedVersions() {
        for (String state : List.of("registered", "failed", "parsed", "extracted", "indexed")) {
            var jdbc = mock(JdbcTemplate.class);
            var parser = mock(EpistemeParser.class);
            var reads = mock(EpistemeReadService.class);
            when(reads.one(any(), eq("version"), eq("ver-1"))).thenReturn(JSONObject.of("parse_revision", 1));
            var actions = new EpistemeActions(jdbc, noopTransactions(), mock(ActionDao.class), mock(FunctionDao.class),
                    mock(AdminService.class), mock(EpistemeAuthority.class), reads, mock(EpistemeExtraction.class));
            actions.setParser(parser);
            when(jdbc.queryForList(contains("episteme_receipt"), anyString())).thenReturn(List.of());
            when(jdbc.queryForList(contains("episteme_version"), eq("ver-1"), eq("doc-1")))
                    .thenReturn(List.of(Map.of("id", "ver-1", "parse_revision", 1, "processing_state", state)));
            when(jdbc.queryForObject(contains("COUNT(*)"), eq(Integer.class), eq("ver-1"), eq(1))).thenReturn(3);
            var params = JSONObject.of("document_id", "doc-1", "idempotency_key", "retry-" + state,
                    "payload", JSONObject.of("document_id", "doc-1", "version_id", "ver-1", "parse_revision", 1, "parse_source", true).toJSONString());
            actions.executeAdmitted(nativeAction("domain-a", "submit-parsed"), params, "en", user(), ExecutionTarget.LIVE, new AuthorizationService.Standalone());
            verifyNoInteractions(parser);
            verify(jdbc, times(List.of("registered", "failed").contains(state) ? 1 : 0))
                    .update(contains("SET processing_state='parsed',processing_error_code=NULL"), eq("ver-1"));
        }
    }

    @Test void parserPassesThroughNode4xxRefusalVerbatimAndKeeps5xxAsExecutionFailure() {
        @SuppressWarnings("unchecked")
        HttpResponse<String> refused = mock(HttpResponse.class);
        when(refused.statusCode()).thenReturn(415);
        when(refused.body()).thenReturn("{\"error\":{\"code\":\"PARSER_FORMAT_UNSUPPORTED\",\"message\":\"暫不支援解析該檔案格式\"}}");
        var error = EpistemeParser.parseFailure(refused);
        assertInstanceOf(OwnerRefusal.class, error);
        assertEquals("PARSER_FORMAT_UNSUPPORTED", ((OwnerRefusal) error).code());
        assertEquals("暫不支援解析該檔案格式", error.getMessage());

        @SuppressWarnings("unchecked")
        HttpResponse<String> unavailable = mock(HttpResponse.class);
        when(unavailable.statusCode()).thenReturn(503);
        when(unavailable.body()).thenReturn("Service unavailable");
        @SuppressWarnings("unchecked")
        HttpResponse<String> forbidden = mock(HttpResponse.class);
        when(forbidden.statusCode()).thenReturn(403);
        when(forbidden.body()).thenReturn("{\"success\":false,\"error\":\"Platform service authorization required\",\"code\":\"FORBIDDEN\"}");
        assertFalse(EpistemeParser.parseFailure(forbidden) instanceof OwnerRefusal);

        var serverError = EpistemeParser.parseFailure(unavailable);
        assertInstanceOf(IllegalStateException.class, serverError);
        assertFalse(serverError instanceof OwnerRefusal);
    }

    @Test void controllerQueryLocalizesJavaErrorCodeByReaderLocaleAndLeavesParserCodeForNode() throws Exception {
        var reads = mock(EpistemeReadService.class);
        var controller = new EpistemeController(null, null, null, null, null, reads, mock(QueryAccessService.class), null, null, null, null);
        ReflectionTestUtils.setField(controller, "langService", packLangService());
        when(reads.query(any(), eq("version"), any(), anyInt())).thenReturn(JSONArray.of(
                JSONObject.of("id", "v-java", "processing_state", "failed", "processing_error_code", "EPISTEME_PROCESSING_FAILED"),
                JSONObject.of("id", "v-node", "processing_state", "failed", "processing_error_code", "PARSER_EMPTY_DOCUMENT")));

        var request = mock(HttpServletRequest.class);
        when(request.getHeader(ControllerConst.LANG_HEADER_KEY)).thenReturn("zh-TW");

        var rows = (JSONArray) controller.query(Map.of("kind", "version"), request);
        assertEquals("文件處理失敗，請檢查文件後重試", rows.getJSONObject(0).getString("processing_error"));
        assertNull(rows.getJSONObject(1).getString("processing_error"));
        assertEquals("PARSER_EMPTY_DOCUMENT", rows.getJSONObject(1).getString("processing_error_code"));
    }
}
