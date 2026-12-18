package io.ontomato.dataengine.service.impl;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberWorkflowGrantSink;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionOperations;

class CapabilityDeletionRetiresGrantsTest {
    private static final String DOMAIN = "d1";

    @Test
    void actionDeleteRetiresActionAndUnreferencedWriteFunctionGrants() {
        var service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
        var actionDao = mock(ActionDao.class);
        var functionDao = mock(FunctionDao.class);
        var metricViewDao = mock(MetricViewDao.class);
        var store = mock(OntologyAgentStore.class);
        var authorization = mock(ActionAuthorization.class);
        var policies = mock(AuthorizationPolicies.class);
        var productRefs = mock(CoreAssetProductReferences.class);
        var scheduledRefs = mock(OntologyScheduleReferences.class);
        var langService = mock(LangService.class);

        when(store.transaction(any())).thenAnswer(inv -> ((Supplier<?>) inv.getArgument(0)).get());
        var subject = mock(SubjectContext.class);
        when(authorization.subject(any(User.class))).thenReturn(subject);

        ReflectionTestUtils.setField(service, "actionDao", actionDao);
        ReflectionTestUtils.setField(service, "functionDao", functionDao);
        ReflectionTestUtils.setField(service, "metricViewDao", metricViewDao);
        ReflectionTestUtils.setField(service, "store", store);
        ReflectionTestUtils.setField(service, "authorization", authorization);
        ReflectionTestUtils.setField(service, "authorizationPolicies", policies);
        ReflectionTestUtils.setField(service, "productReferences", productRefs);
        ReflectionTestUtils.setField(service, "scheduledReferences", scheduledRefs);
        ReflectionTestUtils.setField(service, "langService", langService);

        var action = new Action();
        action.setId("act-1");
        action.setDomainId(DOMAIN);
        action.setName("Update app");
        var writeFn = new Function();
        writeFn.setId("fn-w1");
        writeFn.setDomainId(DOMAIN);
        writeFn.setOperation(Function.OPERATION_WRITE);

        when(actionDao.queryById("act-1")).thenReturn(new Object[]{action, "fn-w1"});
        when(functionDao.queryById("fn-w1")).thenReturn(writeFn);

        var user = new UserDetail();
        user.setId("u1");
        user.setDomainId(DOMAIN);

        service.delete("act-1", "en", user);

        verify(actionDao).delete("act-1");
        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.ACTION, "act-1"));
        verify(functionDao).delete("fn-w1");
        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.WRITE_FUNCTION, "fn-w1"));
    }

    @Test
    void actionDeleteRetiresOnlyActionWhenWriteFunctionIsStillReferenced() {
        var service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
        var actionDao = mock(ActionDao.class);
        var functionDao = mock(FunctionDao.class);
        var store = mock(OntologyAgentStore.class);
        var authorization = mock(ActionAuthorization.class);
        var policies = mock(AuthorizationPolicies.class);
        var productRefs = mock(CoreAssetProductReferences.class);
        var scheduledRefs = mock(OntologyScheduleReferences.class);

        when(store.transaction(any())).thenAnswer(inv -> ((Supplier<?>) inv.getArgument(0)).get());
        when(authorization.subject(any(User.class))).thenReturn(mock(SubjectContext.class));

        ReflectionTestUtils.setField(service, "actionDao", actionDao);
        ReflectionTestUtils.setField(service, "functionDao", functionDao);
        ReflectionTestUtils.setField(service, "store", store);
        ReflectionTestUtils.setField(service, "authorization", authorization);
        ReflectionTestUtils.setField(service, "authorizationPolicies", policies);
        ReflectionTestUtils.setField(service, "productReferences", productRefs);
        ReflectionTestUtils.setField(service, "scheduledReferences", scheduledRefs);

        var action = new Action();
        action.setId("act-2");
        action.setDomainId(DOMAIN);
        var writeFn = new Function();
        writeFn.setId("fn-shared");
        writeFn.setDomainId(DOMAIN);
        writeFn.setOperation(Function.OPERATION_WRITE);

        when(actionDao.queryById("act-2")).thenReturn(new Object[]{action, "fn-shared"});
        when(functionDao.queryById("fn-shared")).thenReturn(writeFn);
        when(actionDao.referencesFunction("fn-shared")).thenReturn(true);

        var user = new UserDetail();
        user.setId("u1");
        user.setDomainId(DOMAIN);

        service.delete("act-2", "en", user);

        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.ACTION, "act-2"));
        verify(functionDao, never()).delete("fn-shared");
        verify(policies, never()).retireObject(new ObjectTarget(DOMAIN, Kind.WRITE_FUNCTION, "fn-shared"));
    }

    @Test
    void expiredUnpublishedActionCleanupRetiresGrants() {
        var service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
        var actionDao = mock(ActionDao.class);
        var functionDao = mock(FunctionDao.class);
        var store = mock(OntologyAgentStore.class);
        var policies = mock(AuthorizationPolicies.class);
        var productRefs = mock(CoreAssetProductReferences.class);

        when(store.transaction(any())).thenAnswer(inv -> ((Supplier<?>) inv.getArgument(0)).get());
        ReflectionTestUtils.setField(service, "actionDao", actionDao);
        ReflectionTestUtils.setField(service, "functionDao", functionDao);
        ReflectionTestUtils.setField(service, "store", store);
        ReflectionTestUtils.setField(service, "authorizationPolicies", policies);
        ReflectionTestUtils.setField(service, "productReferences", productRefs);

        var draft = new Action();
        draft.setId("act-draft");
        draft.setDomainId(DOMAIN);
        draft.setStatus(Action.STATUS_PENDING_REVIEW);
        draft.setAdopted(false);
        draft.setModifyTimestamp(100L);
        when(actionDao.queryById("act-draft")).thenReturn(new Object[]{draft, null});

        service.deleteExpiredUnpublishedAction("act-draft", DOMAIN, 10_000L, 1_000L);

        verify(actionDao).delete("act-draft");
        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.ACTION, "act-draft"));
    }

    @Test
    void functionDeleteRetiresReadAndWriteFunctionGrantsButSkipsProductFunctions() throws Exception {
        var service = new FunctionServiceImpl();
        var functionDao = mock(FunctionDao.class);
        var metricViewDao = mock(MetricViewDao.class);
        var actionDao = mock(ActionDao.class);
        var definitions = mock(CapabilityDefinitions.class);
        var policies = mock(AuthorizationPolicies.class);
        var productRefs = mock(CoreAssetProductReferences.class);
        var scheduledTasks = mock(OntologyScheduleReferences.class);
        var langService = mock(LangService.class);

        ReflectionTestUtils.setField(service, "functionDao", functionDao);
        ReflectionTestUtils.setField(service, "metricViewDao", metricViewDao);
        ReflectionTestUtils.setField(service, "actionDao", actionDao);
        ReflectionTestUtils.setField(service, "definitions", definitions);
        ReflectionTestUtils.setField(service, "firstPublication", policies);
        ReflectionTestUtils.setField(service, "productReferences", productRefs);
        ReflectionTestUtils.setField(service, "scheduledTasks", scheduledTasks);
        ReflectionTestUtils.setField(service, "langService", langService);

        var readFn = new Function();
        readFn.setId("fn-r");
        readFn.setDomainId(DOMAIN);
        readFn.setOperation(Function.OPERATION_READ);
        when(functionDao.queryById("fn-r")).thenReturn(readFn);

        var writeFn = new Function();
        writeFn.setId("fn-w");
        writeFn.setDomainId(DOMAIN);
        writeFn.setOperation(Function.OPERATION_WRITE);
        when(functionDao.queryById("fn-w")).thenReturn(writeFn);

        var productFn = new Function();
        productFn.setId("fn-p");
        productFn.setDomainId(DOMAIN);
        productFn.setOperation(Function.OPERATION_PRODUCT);
        when(functionDao.queryById("fn-p")).thenReturn(productFn);

        service.delete("fn-r", DOMAIN, "en");
        service.delete("fn-w", DOMAIN, "en");
        service.deleteExpiredUnreferencedFunction(productFn);

        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.READ_FUNCTION, "fn-r"));
        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.WRITE_FUNCTION, "fn-w"));
        verify(policies, never()).retireObject(new ObjectTarget(DOMAIN, Kind.READ_FUNCTION, "fn-p"));
        verify(policies, never()).retireObject(new ObjectTarget(DOMAIN, Kind.WRITE_FUNCTION, "fn-p"));

        service.deleteExpiredUnreferencedFunction(readFn);
        verify(productRefs).isReferenced(DOMAIN, Asset.FUNCTION, "fn-r");
    }

    @Test
    void metricViewDeleteRetiresMetricAndUnreferencedReadFunctionGrants() {
        var service = new MetricViewServiceImpl();
        var metricViewDao = mock(MetricViewDao.class);
        var functionDao = mock(FunctionDao.class);
        var definitions = mock(CapabilityDefinitions.class);
        var policies = mock(AuthorizationPolicies.class);
        var productRefs = mock(CoreAssetProductReferences.class);
        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());

        ReflectionTestUtils.setField(service, "metricViewDao", metricViewDao);
        ReflectionTestUtils.setField(service, "functionDao", functionDao);
        ReflectionTestUtils.setField(service, "definitions", definitions);
        ReflectionTestUtils.setField(service, "firstPublication", policies);
        ReflectionTestUtils.setField(service, "productReferences", productRefs);
        ReflectionTestUtils.setField(service, "transactionManager", txManager);

        var metric = new MetricView();
        metric.setId("m1");
        metric.setDomainId(DOMAIN);
        var readFn = new Function();
        readFn.setId("fn-m1");
        readFn.setDomainId(DOMAIN);
        readFn.setOperation(Function.OPERATION_READ);

        when(metricViewDao.queryById("m1", DOMAIN)).thenReturn(new Object[]{metric, "fn-m1"});
        when(functionDao.queryById("fn-m1")).thenReturn(readFn);

        service.delete("m1", DOMAIN, "en");

        verify(metricViewDao).delete("m1", DOMAIN);
        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.METRIC, "m1"));
        verify(functionDao).delete("fn-m1");
        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.READ_FUNCTION, "fn-m1"));
    }

    @Test
    void workflowDeleteRetiresWorkflowGrants() {
        var workflowDao = mock(WorkflowDao.class);
        var actionDao = mock(ActionDao.class);
        var grants = mock(MemberWorkflowGrantSink.class);
        var definitions = mock(CapabilityDefinitions.class);
        var policies = mock(AuthorizationPolicies.class);
        TransactionOperations tx = new TransactionOperations() {
            @Override
            public <T> T execute(TransactionCallback<T> action) {
                return action.doInTransaction(new SimpleTransactionStatus());
            }
        };
        var service = new WorkflowServiceImpl(
                workflowDao, actionDao, grants, mock(AdminService.class),
                mock(WorkflowMetricGenerator.class), tx, definitions,
                mock(MemberSubjectDirectory.class), mock(AgentExecutionIdentity.class),
                mock(UserCredentials.class), mock(DomainCoauthorValidator.class));
        ReflectionTestUtils.setField(service, "authorizationPolicies", policies);

        var wf = new Workflow();
        wf.setId("wf-1");
        wf.setDomainId(DOMAIN);
        wf.setStatus(Workflow.STATUS_DRAFT);
        when(workflowDao.queryByIdForUpdate("wf-1", DOMAIN)).thenReturn(wf);

        service.delete("wf-1", DOMAIN, "en");

        verify(workflowDao).delete("wf-1");
        verify(policies).retireObject(new ObjectTarget(DOMAIN, Kind.WORKFLOW, "wf-1"));
    }
}
