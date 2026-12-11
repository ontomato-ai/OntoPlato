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

class WorkbenchAccessReadsTest {
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final SubjectContext subject = mock(SubjectContext.class);

    private void decide(String operationId, boolean allowed) {
        when(authorization.decide(subject, new Management(operationId)))
            .thenReturn(allowed ? new Decision(true, null, null) : new Decision(false, "FORBIDDEN", "Not granted"));
    }

    @Test
    void answersCaseSetCreateAndChangeEachByItsOwnManagementOperation() throws Exception {
        decide("ops.autotest.case-sets.create", false);
        decide("ops.autotest.case-sets.change", true);

        var read = new WorkbenchManagementOperations(new ObjectMapper()).autotestCaseSetWriteAccess(authorization);

        assertEquals("platform:AutotestCaseSet", read.type());
        assertEquals("writeAccess", read.name());
        assertEquals(Map.of("create", false, "change", true), read.handler().read(subject, Map.of()));
    }

    @Test
    void answersFeedbackDiagnosisByTheEvidenceReadRight() throws Exception {
        decide("ops.evidence.read", false);

        var read = new WorkbenchManagementOperations(new ObjectMapper()).feedbackDiagnosisAccess(authorization);

        assertEquals("platform:FeedbackRecord", read.type());
        assertEquals("diagnosisAccess", read.name());
        assertEquals(false, read.handler().read(subject, Map.of()));
    }
}
