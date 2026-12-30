package io.ontomato.dataengine.gewu;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.service.FunctionPackage;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;

class GewuCapabilitiesTest {
    final FunctionDao functions = mock(FunctionDao.class);
    final ActionDao actions = mock(ActionDao.class);
    final SysDomainDao domains = mock(SysDomainDao.class);
    final MetricViewDao metrics = mock(MetricViewDao.class);
    final GewuCapabilities packageUnderTest = new GewuCapabilities(domains, functions, actions, metrics, mock(JdbcTemplate.class),
            mock(PlatformTransactionManager.class), "");

    @Test void disabledByDefault() {
        packageUnderTest.run(null);
        verifyNoInteractions(domains, functions, actions, metrics);
    }

    @Test void syncTaskMetricIsScopedAndInstalledOnce() throws Exception {
        var metric = GewuCapabilities.syncTaskMetric("one");
        var read = metric.getFunction();
        assertNotEquals(metric.getId(), GewuCapabilities.syncTaskMetric("two").getId());
        assertEquals(Function.OPERATION_READ, read.getOperation());
        assertTrue(FunctionPackage.isExplanationReady(read));
        assertEquals(4, read.getParameters().size());
        packageUnderTest.installSyncMetric(metric);
        when(functions.queryById(read.getId())).thenReturn(read);
        when(metrics.queryById(metric.getId(), "one")).thenReturn(new Object[]{metric, read.getId()});
        packageUnderTest.installSyncMetric(metric);
        when(metrics.queryById(metric.getId(), "one")).thenReturn(new Object[]{metric, "wrong"});
        assertThrows(IllegalStateException.class, () -> packageUnderTest.installSyncMetric(metric));
        verify(functions, times(1)).save(read, "zh-CN");
        verify(metrics, times(1)).insertDomainConfig(eq(metric), anyString(), isNull(), eq(java.util.List.of()));
        verifyNoInteractions(actions);
    }

    @Test void supportedPackagesAndIdempotentRegistration() throws Exception {
        var read = GewuCapabilities.definition("one", false);
        var action = GewuCapabilities.prepareAction("one");
        var write = action.getFunction();
        assertEquals(Function.OPERATION_READ, read.getOperation());
        assertTrue(FunctionPackage.isExplanationReady(read));
        assertEquals(8, read.getReturnDef().getColumnLabels().size());
        assertEquals(Function.OPERATION_WRITE, write.getOperation());
        assertTrue(write.getFrozenWriteClasses().isEmpty());
        assertEquals(Action.ORIGIN_SYSTEM, action.getOrigin());
        assertNotEquals(action.getId(), GewuCapabilities.prepareAction("two").getId());
        packageUnderTest.install("one", read, action);
        when(functions.queryById(read.getId())).thenReturn(read);
        when(functions.queryById(write.getId())).thenReturn(write);
        when(actions.queryById(action.getId())).thenReturn(new Object[]{action, write.getId()});
        packageUnderTest.install("one", read, action);
        verify(functions, times(1)).save(read, "zh-CN");
        verify(actions, times(1)).saveDraft(action, "zh-CN");
    }

    @Test void occupiedIdIsNotOverwritten() throws Exception {
        var read = GewuCapabilities.definition("one", false);
        var action = GewuCapabilities.prepareAction("one");
        when(functions.queryById(read.getId())).thenReturn(new Function());
        assertThrows(IllegalStateException.class, () -> packageUnderTest.install("one", read, action));
        verify(functions, never()).save(any(), anyString());
        verify(actions, never()).saveDraft(any(), anyString());
    }
}
