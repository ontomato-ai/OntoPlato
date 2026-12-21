package io.ontomato.dataengine.gewu;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.service.FunctionPackage;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;

class GewuCapabilitiesTest {
    final FunctionDao functions = mock(FunctionDao.class);
    final ActionDao actions = mock(ActionDao.class);
    final SysDomainDao domains = mock(SysDomainDao.class);
    final GewuCapabilities packageUnderTest = new GewuCapabilities(domains, functions, actions, mock(JdbcTemplate.class),
            mock(PlatformTransactionManager.class), "");

    @Test void disabledByDefault() {
        packageUnderTest.run(null);
        verifyNoInteractions(domains, functions, actions);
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
