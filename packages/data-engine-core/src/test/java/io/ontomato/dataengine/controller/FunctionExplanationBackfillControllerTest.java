package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.core.bean.SimpleUser;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.impl.DomainSvcImpl;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.FunctionReExplainJobService;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

class FunctionExplanationBackfillControllerTest {
    private final DomainSvcImpl domains = mock(DomainSvcImpl.class);
    private final FunctionReExplainJobService jobs = mock(FunctionReExplainJobService.class);
    private final FunctionDao functions = mock(FunctionDao.class);
    private final FunctionExplanationBackfillController controller =
            new FunctionExplanationBackfillController(domains, jobs, functions);

    @Test
    void domainlessSuperAdminCanStartAndReadBackfill() {
        var ids = List.of("a", "b");
        var state = JSONObject.of("jobId", "job-a", "domainId", "a", "status", "running");
        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser)
                    .thenReturn(new SimpleUser(SystemUtils.SUPER_ADMIN, "login", "Operator", true, null));
            when(domains.listDomainIds()).thenReturn(ids);
            when(jobs.startBackfill(ids, SystemUtils.SUPER_ADMIN, "Operator", "en")).thenReturn(List.of(state));
            when(jobs.backfillStatus("job-a", SystemUtils.SUPER_ADMIN)).thenReturn(state);

            assertEquals(List.of(state), controller.start("en", null).get("data"));
            assertEquals(state, controller.status("job-a", "en").getJSONObject("data"));
        }
    }

    @Test
    void superAdminCanBackfillOneExistingDomain() {
        var state = JSONObject.of("jobId", "job-b", "domainId", "b", "status", "queued");
        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser)
                    .thenReturn(new SimpleUser(SystemUtils.SUPER_ADMIN, "login", "Operator", true, null));
            when(domains.listDomainIds()).thenReturn(List.of("a", "b"));
            when(jobs.startBackfill(List.of("b"), SystemUtils.SUPER_ADMIN, "Operator", "en"))
                    .thenReturn(List.of(state));

            assertEquals(List.of(state), controller.start("en", "b").get("data"));
        }
    }

    @Test
    void unknownDomainDoesNotCreateAJob() {
        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser)
                    .thenReturn(new SimpleUser(SystemUtils.SUPER_ADMIN, "login", "Operator", true, null));
            when(domains.listDomainIds()).thenReturn(List.of("a"));

            var denied = assertThrows(ResponseStatusException.class, () -> controller.start("en", "unknown"));
            assertEquals(404, denied.getStatusCode().value());
            var missing = assertThrows(ResponseStatusException.class, () -> controller.readiness("en", "unknown"));
            assertEquals(404, missing.getStatusCode().value());
            verifyNoInteractions(jobs, functions);
        }
    }

    @Test
    void readinessUsesTheExecutionGateAndReportsMissingSegmentsInTheSelectedDomain() {
        var writerWithoutSegments = new Function();
        writerWithoutSegments.setId("writer-no-segments");
        writerWithoutSegments.setOperation(Function.OPERATION_WRITE);
        writerWithoutSegments.setFiles(List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint(1)\n")));
        writerWithoutSegments.setBusinessMeaning(new BusinessMeaning());
        writerWithoutSegments.setCodeHash(FunctionPackage.hash(writerWithoutSegments.getFiles()));
        writerWithoutSegments.setExplanationVersion(Function.EXPLANATION_VERSION);

        var writerReady = new Function();
        writerReady.setId("writer-ready");
        writerReady.setOperation(Function.OPERATION_WRITE);
        writerReady.setFiles(List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint(1)\n")));
        writerReady.setBusinessMeaning(new BusinessMeaning());
        writerReady.setCodeSegments(JSONArray.of(JSONObject.of("kind", "UPDATE_OBJECT", "class", "Order")));
        writerReady.setCodeHash(FunctionPackage.hash(writerReady.getFiles()));
        writerReady.setExplanationVersion(Function.EXPLANATION_VERSION);

        var readerMissingSegments = new Function();
        readerMissingSegments.setId("reader-ready");
        readerMissingSegments.setOperation(Function.OPERATION_READ);
        readerMissingSegments.setFiles(List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint(1)\n")));
        readerMissingSegments.setBusinessMeaning(new BusinessMeaning());
        readerMissingSegments.setCodeHash(FunctionPackage.hash(readerMissingSegments.getFiles()));
        readerMissingSegments.setExplanationVersion(Function.EXPLANATION_VERSION);
        var returns = new ReturnDef();
        returns.setSourceAnalysis(FunctionPackage.toSourceAnalysis(
                JSONArray.of(JSONObject.of("key", "value", "transform", "Project object ID",
                        "sources", JSONArray.of(JSONObject.of("className", "Order", "attrName", "id", "use", "detail")))),
                null, List.of(JSONObject.of("className", "Order", "attrs", List.of(JSONObject.of("name", "id"))))));
        readerMissingSegments.setReturnDef(returns);

        var readerUnexplained = new Function();
        readerUnexplained.setId("reader-unexplained");
        readerUnexplained.setOperation(Function.OPERATION_READ);
        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser)
                    .thenReturn(new SimpleUser(SystemUtils.SUPER_ADMIN, "login", "Operator", true, null));
            when(domains.listDomainIds()).thenReturn(List.of("a", "b"));
            when(functions.queryExecutableByDomain("b")).thenReturn(
                    List.of(writerWithoutSegments, writerReady, readerMissingSegments, readerUnexplained));

            assertEquals(JSONObject.of("b", List.of(
                    JSONObject.of("id", "writer-no-segments", "operation", Function.OPERATION_WRITE,
                            "ready", false, "missingSegments", false),
                    JSONObject.of("id", "writer-ready", "operation", Function.OPERATION_WRITE,
                            "ready", true, "missingSegments", false),
                    JSONObject.of("id", "reader-ready", "operation", Function.OPERATION_READ,
                            "ready", true, "missingSegments", true),
                    JSONObject.of("id", "reader-unexplained", "operation", Function.OPERATION_READ,
                            "ready", false, "missingSegments", false))),
                    controller.readiness("en", "b").getJSONObject("data"));
            verifyNoInteractions(jobs);
        }
    }

    @Test
    void aDomainUserCannotStartOrReadBackfill() {
        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser)
                    .thenReturn(new SimpleUser("domain-editor", "login", "Editor", true, "a"));
            assertEquals("Only a super administrator can start function explanation backfill.",
                    assertThrows(ServiceException.class, () -> controller.start("en", "a")).getMessage());
            assertEquals("只有超管可以发起函数解释补缺。",
                    assertThrows(ServiceException.class, () -> controller.start("zh-CN", null)).getMessage());
            assertEquals("Only a super administrator can view function explanation backfill jobs.",
                    assertThrows(ServiceException.class, () -> controller.status("job-a", "en")).getMessage());
            assertEquals("只有超管可以查看函数解释补缺任务。",
                    assertThrows(ServiceException.class, () -> controller.status("job-a", "zh-CN")).getMessage());
            assertThrows(ServiceException.class, () -> controller.readiness("en", null));
            verifyNoInteractions(domains, jobs, functions);
        }
    }
}
