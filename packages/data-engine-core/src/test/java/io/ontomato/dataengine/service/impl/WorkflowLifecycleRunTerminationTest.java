package io.ontomato.dataengine.service.impl;

import static org.hamcrest.Matchers.containsString;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.controller.WorkflowController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.PraxisWorkflowRunClient;
import io.ontomato.dataengine.service.PraxisWorkflowRunClient.TerminationCause;
import io.ontomato.dataengine.service.PraxisWorkflowRunClient.TerminationResult;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberWorkflowGrantSink;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.stream.Collectors;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.InOrder;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionOperations;

class WorkflowLifecycleRunTerminationTest {

    private static final String DOMAIN = "univ_demo";

    private WorkflowDao workflows;
    private ActionDao actions;
    private MemberWorkflowGrantSink grants;
    private WorkflowMetricGenerator metricGenerator;
    private PraxisWorkflowRunClient praxisRuns;
    private List<String> orderLog;
    private WorkflowServiceImpl service;

    @BeforeEach
    void setUp() {
        workflows = mock(WorkflowDao.class);
        actions = mock(ActionDao.class);
        grants = mock(MemberWorkflowGrantSink.class);
        metricGenerator = mock(WorkflowMetricGenerator.class);
        praxisRuns = mock(PraxisWorkflowRunClient.class);
        orderLog = new ArrayList<>();

        TransactionOperations tx = new TransactionOperations() {
            @Override
            public <T> T execute(TransactionCallback<T> action) {
                orderLog.add("tx.begin");
                T result = action.doInTransaction(mock(TransactionStatus.class));
                orderLog.add("tx.commit");
                return result;
            }
        };

        MemberSubjectDirectory subjects = mock(MemberSubjectDirectory.class);
        when(subjects.subjectsInDomain(anyString())).thenReturn(List.of());
        service = new WorkflowServiceImpl(
                workflows,
                actions,
                grants,
                mock(AdminService.class),
                metricGenerator,
                tx,
                mock(CapabilityDefinitions.class),
                subjects,
                mock(AgentExecutionIdentity.class),
                mock(UserCredentials.class), mock(DomainCoauthorValidator.class));
        service.setPraxisRuns(praxisRuns);

        Action action = new Action();
        action.setDomainId(DOMAIN);
        action.setId("act-1");
        action.setStatus(Action.STATUS_PUBLISHED);
        when(actions.queryById("act-1")).thenReturn(new Object[] { action, null });
        when(metricGenerator.generate(any())).thenReturn(new WorkflowMetricGenerator.Generated(List.of(), List.of()));
    }

    private Workflow sampleWorkflow(String status, int version) {
        WorkflowStep step = new WorkflowStep();
        step.setStepNo(1);
        step.setName("Approve");
        step.setRoleCode("approver");
        step.setActionId("act-1");
        step.setScope(GrantScope.Kind.all);
        Workflow wf = new Workflow();
        wf.setId("wf-1");
        wf.setDomainId(DOMAIN);
        wf.setName("Approval Flow");
        wf.setStatus(status);
        wf.setVersion(version);
        wf.setSteps(List.of(step));
        return wf;
    }

    @Test
    void activateCommitsBeforeTerminatingSupersededRunsAndSurfacesPraxisWarningInNotes() {
        Workflow wf = sampleWorkflow(Workflow.STATUS_ACTIVE, 2);
        when(workflows.queryByIdForUpdate("wf-1", DOMAIN)).thenReturn(wf);
        when(workflows.publishVersion(wf)).thenReturn(3);
        when(praxisRuns.terminateActiveRuns(DOMAIN, "wf-1", TerminationCause.SUPERSEDED, 3, "zh-CN"))
                .thenAnswer(inv -> {
                    orderLog.add("praxis.terminate");
                    return new TerminationResult(0, "未能自动终止旧版在途实例，请检查 Praxis 服务状态。");
                });

        Workflow activated = service.activate("wf-1", DOMAIN, "u-admin", "zh-CN");

        assertEquals(Workflow.STATUS_ACTIVE, activated.getStatus());
        assertEquals(3, activated.getVersion());
        assertEquals(List.of("tx.begin", "tx.commit", "praxis.terminate"), orderLog);
        assertEquals(List.of("未能自动终止旧版在途实例，请检查 Praxis 服务状态。"), activated.getActivationNotes());
    }

    @Test
    void activateDoesNotTerminateRunsWhenValidationFails() {
        Workflow invalid = sampleWorkflow(Workflow.STATUS_DRAFT, 0);
        invalid.getSteps().getFirst().setActionId("");
        when(workflows.queryByIdForUpdate("wf-1", DOMAIN)).thenReturn(invalid);

        assertThrows(IllegalArgumentException.class,
                () -> service.activate("wf-1", DOMAIN, "u-admin", "zh-CN"));
        verifyNoInteractions(praxisRuns);
    }

    @Test
    void deactivateAndDeleteCommitBeforeTerminatingActiveRuns() {
        Workflow active = sampleWorkflow(Workflow.STATUS_ACTIVE, 2);
        when(workflows.queryByIdForUpdate("wf-1", DOMAIN)).thenReturn(active);
        when(praxisRuns.terminateActiveRuns(DOMAIN, "wf-1", TerminationCause.DEACTIVATED, null, "zh-CN"))
                .thenAnswer(inv -> {
                    orderLog.add("praxis.deactivate");
                    return new TerminationResult(1, null);
                });

        Workflow deactivated = service.deactivate("wf-1", DOMAIN, "u-admin", "zh-CN");
        assertEquals(Workflow.STATUS_INACTIVE, deactivated.getStatus());
        assertEquals(List.of("tx.begin", "tx.commit", "praxis.deactivate"), orderLog);
        assertNull(deactivated.getActivationNotes());

        orderLog.clear();
        Workflow inactive = sampleWorkflow(Workflow.STATUS_INACTIVE, 2);
        when(workflows.queryByIdForUpdate("wf-1", DOMAIN)).thenReturn(inactive);
        when(praxisRuns.terminateActiveRuns(DOMAIN, "wf-1", TerminationCause.DELETED, null, "en-US"))
                .thenAnswer(inv -> {
                    orderLog.add("praxis.delete");
                    return new TerminationResult(0, null);
                });

        service.delete("wf-1", DOMAIN, "en-US");
        assertEquals(List.of("tx.begin", "tx.commit", "praxis.delete"), orderLog);
        InOrder order = inOrder(workflows, praxisRuns);
        order.verify(workflows).delete("wf-1");
        order.verify(praxisRuns).terminateActiveRuns(DOMAIN, "wf-1", TerminationCause.DELETED, null, "en-US");
    }

    @Test
    void queryControllerOnlyCountsActiveRunsWhenRequestedAndMarksUnavailableExplicitly() throws Exception {
        WorkflowService workflowService = mock(WorkflowService.class);
        WorkflowDao workflowDao = mock(WorkflowDao.class);
        Workflow wf = sampleWorkflow(Workflow.STATUS_ACTIVE, 2);
        when(workflowService.queryById("wf-1", DOMAIN)).thenReturn(wf);
        when(workflowService.countActiveRuns("wf-1", DOMAIN)).thenReturn(2, (Integer) null);

        WorkflowController controller = new WorkflowController();
        ReflectionTestUtils.setField(controller, "workflowService", workflowService);
        ReflectionTestUtils.setField(controller, "workflowDao", workflowDao);

        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller)
                .setMessageConverters(new MappingJackson2HttpMessageConverter())
                .build();

        User user = mock(User.class);
        when(user.getId()).thenReturn("u-admin");
        when(user.getDomainId()).thenReturn(DOMAIN);

        try (var mocked = mockStatic(SystemUtils.class)) {
            mocked.when(SystemUtils::getCurUser).thenReturn(user);

            // Plain /workflow/query does not invoke Praxis.
            mvc.perform(post("/workflow/query")
                            .contentType(MediaType.APPLICATION_JSON)
                            .content("{\"id\":\"wf-1\"}"))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(true))
                    .andExpect(jsonPath("$.data.activeRunCount").doesNotExist())
                    .andExpect(jsonPath("$.data.activeRunCountUnavailable").doesNotExist());
            verify(workflowService, never()).countActiveRuns(anyString(), anyString());

            // Explicit includeActiveRunCount returns count when Praxis succeeds.
            mvc.perform(post("/workflow/query")
                            .contentType(MediaType.APPLICATION_JSON)
                            .content("{\"id\":\"wf-1\",\"includeActiveRunCount\":true}"))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data.activeRunCount").value(2))
                    .andExpect(jsonPath("$.data.activeRunCountUnavailable").doesNotExist());

            // Explicit includeActiveRunCount flags activeRunCountUnavailable when Praxis fails.
            mvc.perform(post("/workflow/query")
                            .contentType(MediaType.APPLICATION_JSON)
                            .content("{\"id\":\"wf-1\",\"includeActiveRunCount\":true}"))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data.activeRunCount").doesNotExist())
                    .andExpect(jsonPath("$.data.activeRunCountUnavailable").value(true));

            var impacts = List.of(
                    "Activate “Approval Flow” and grant the step roles permission to run their actions?",
                    "Deactivate “Approval Flow” and revoke the permissions granted by this workflow?",
                    "Delete “Approval Flow” and all its revisions?");
            var verbs = List.of("activate", "deactivate", "delete");
            for (int i = 0; i < verbs.size(); i++) {
                String path = "/workflow/panel/" + verbs.get(i) + "/inspect";
                String base = impacts.get(i);
                when(workflowService.countActiveRuns("wf-1", DOMAIN)).thenReturn(0, 1, 3, null);
                var request = post(path).locale(Locale.ENGLISH).contentType(MediaType.APPLICATION_JSON)
                        .content(impactRequest("wf-1"));
                mvc.perform(request).andExpect(status().isOk())
                        .andExpect(jsonPath("$.data.summary").value(base))
                        .andExpect(jsonPath("$.data.total").value(1))
                        .andExpect(jsonPath("$.data.objects[0].label").value("Approval Flow"))
                        .andExpect(jsonPath("$.data.objects[0].target.objectType").value("platform:Workflow"))
                        .andExpect(jsonPath("$.data.objects[0].target.primaryKey").value("wf-1"));
                mvc.perform(request).andExpect(jsonPath("$.data.summary")
                        .value(base + " 1 in-progress run will be terminated."));
                mvc.perform(request).andExpect(jsonPath("$.data.summary")
                        .value(base + " 3 in-progress runs will be terminated."));
                mvc.perform(request.locale(Locale.SIMPLIFIED_CHINESE))
                        .andExpect(jsonPath("$.data.summary").value(containsString("未能获取进行中的实例数")));
            }

            Workflow restock = sampleWorkflow(Workflow.STATUS_DRAFT, 1);
            restock.setId("wf-2");
            restock.setName("Restock");
            when(workflowService.queryById("wf-2", DOMAIN)).thenReturn(restock);
            when(workflowService.countActiveRuns("wf-2", DOMAIN)).thenReturn(1);
            mvc.perform(post("/workflow/panel/delete/inspect").locale(Locale.ENGLISH)
                            .contentType(MediaType.APPLICATION_JSON).content(impactRequest("wf-2", "wf-1")))
                    .andExpect(jsonPath("$.data.summary")
                            .value("Delete “Restock” and all its revisions? 1 in-progress run will be terminated."))
                    .andExpect(jsonPath("$.data.total").value(2))
                    .andExpect(jsonPath("$.data.objects[0].target.primaryKey").value("wf-2"))
                    .andExpect(jsonPath("$.data.objects[1].target.primaryKey").value("wf-1"));
            mvc.perform(post("/workflow/panel/delete/inspect").locale(Locale.FRENCH)
                            .contentType(MediaType.APPLICATION_JSON).content(impactRequest("wf-2", "removed")))
                    .andExpect(jsonPath("$.success").value(false))
                    .andExpect(jsonPath("$.code").value("WORKFLOW_NOT_FOUND"))
                    .andExpect(jsonPath("$.message").value("Processus introuvable"));
            verify(workflowService, never()).countActiveRuns("removed", DOMAIN);
        }

        when(praxisRuns.countActiveRuns(DOMAIN, "wf-1")).thenReturn(2, (Integer) null);
        assertEquals(2, service.countActiveRuns("wf-1", DOMAIN));
        assertNull(service.countActiveRuns("wf-1", DOMAIN));
    }

    private static String impactRequest(String... ids) {
        return Arrays.stream(ids).map(id ->
                """
                {"target":{"kind":"object","objectType":"platform:Workflow","primaryKey":"%s"},"input":{}}
                """.formatted(id)).collect(Collectors.joining(",", "{\"calls\":[", "]}"));
    }
}
