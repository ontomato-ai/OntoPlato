package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Decision;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import java.util.Map;
import org.junit.jupiter.api.Test;

class CaseSetWriteAccessReadTest {
    @Test
    void answersCreateAndChangeEachByItsOwnManagementOperation() throws Exception {
        var authorization = mock(AuthorizationService.class);
        var subject = mock(SubjectContext.class);
        when(authorization.decide(subject, new Management("ops.autotest.case-sets.create")))
            .thenReturn(new Decision(false, "FORBIDDEN", "No create right"));
        when(authorization.decide(subject, new Management("ops.autotest.case-sets.change")))
            .thenReturn(new Decision(true, null, null));

        var read = new WorkbenchManagementOperations(new ObjectMapper()).autotestCaseSetWriteAccess(authorization);

        assertEquals("platform:AutotestCaseSet", read.type());
        assertEquals("writeAccess", read.name());
        assertEquals(Map.of("create", false, "change", true), read.handler().read(subject, Map.of()));
    }
}
