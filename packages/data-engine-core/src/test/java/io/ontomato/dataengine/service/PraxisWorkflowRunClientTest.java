package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.service.PraxisWorkflowRunClient.TerminationCause;
import java.io.IOException;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class PraxisWorkflowRunClientTest {

    @Test
    void returnsZeroAndSkipsTerminationWhenPraxisIsUnconfigured() {
        HttpClient http = mock(HttpClient.class);
        var client = new PraxisWorkflowRunClient("", "", http, new long[] { 0L });

        assertEquals(0, client.countActiveRuns("univ_demo", "wf-1"));
        var terminated = client.terminateActiveRuns("univ_demo", "wf-1", TerminationCause.SUPERSEDED, 3, "zh-CN");
        assertEquals(0, terminated.terminatedCount());
        assertNull(terminated.warning());
        verifyNoInteractions(http);
    }

    @Test
    @SuppressWarnings("unchecked")
    void countsActiveRunsAndTreats404AsZeroAndErrorsAsUnavailable() throws Exception {
        HttpClient http = mock(HttpClient.class);
        HttpResponse<String> ok = mock(HttpResponse.class);
        when(ok.statusCode()).thenReturn(200);
        when(ok.body()).thenReturn("{\"domainId\":\"univ_demo\",\"workflowId\":\"wf-1\",\"count\":3}");

        HttpResponse<String> missing = mock(HttpResponse.class);
        when(missing.statusCode()).thenReturn(404);
        when(missing.body()).thenReturn("{\"error\":\"Domain not found\"}");

        HttpResponse<String> failed = mock(HttpResponse.class);
        when(failed.statusCode()).thenReturn(503);
        when(failed.body()).thenReturn("{\"error\":\"db down\"}");

        when(http.send(any(HttpRequest.class), any(HttpResponse.BodyHandler.class)))
                .thenReturn(ok, missing, failed);

        var client = new PraxisWorkflowRunClient("http://praxis.example:18600/", "admin-secret", http, new long[] { 0L });

        assertEquals(3, client.countActiveRuns("univ_demo", "wf-1"));
        assertEquals(0, client.countActiveRuns("univ_demo", "wf-1"));
        assertNull(client.countActiveRuns("univ_demo", "wf-1"));

        ArgumentCaptor<HttpRequest> captor = ArgumentCaptor.forClass(HttpRequest.class);
        verify(http, times(3)).send(captor.capture(), any());
        HttpRequest first = captor.getAllValues().getFirst();
        assertEquals("http://praxis.example:18600/internal/domains/univ_demo/workflows/wf-1/active-runs/count",
                first.uri().toString());
        assertEquals("admin-secret", first.headers().firstValue(PraxisServiceAuthentication.HEADER).orElse(""));
    }

    @Test
    @SuppressWarnings("unchecked")
    void retriesTransient5xxAndReturnsTerminatedCount() throws Exception {
        HttpClient http = mock(HttpClient.class);
        HttpResponse<String> transientError = mock(HttpResponse.class);
        when(transientError.statusCode()).thenReturn(502);
        when(transientError.body()).thenReturn("bad gateway");

        HttpResponse<String> ok = mock(HttpResponse.class);
        when(ok.statusCode()).thenReturn(200);
        when(ok.body()).thenReturn("{\"terminatedCount\":2}");

        when(http.send(any(HttpRequest.class), any(HttpResponse.BodyHandler.class)))
                .thenReturn(transientError, ok);

        var client = new PraxisWorkflowRunClient("http://praxis.example:18600", "admin-secret", http, new long[] { 0L });
        var result = client.terminateActiveRuns("univ_demo", "wf-1", TerminationCause.SUPERSEDED, 4, "zh-CN");

        assertEquals(2, result.terminatedCount());
        assertNull(result.warning());
        verify(http, times(2)).send(any(HttpRequest.class), any());
    }

    @Test
    @SuppressWarnings("unchecked")
    void returnsLocalizedWarningAfterRetriesExhaustedWithoutThrowing() throws Exception {
        HttpClient http = mock(HttpClient.class);
        when(http.send(any(HttpRequest.class), any(HttpResponse.BodyHandler.class)))
                .thenThrow(new IOException("connection refused"));

        var client = new PraxisWorkflowRunClient("http://praxis.example:18600", "admin-secret", http, new long[] { 0L });
        var zh = client.terminateActiveRuns("univ_demo", "wf-1", TerminationCause.SUPERSEDED, 4, "zh-CN");
        var en = client.terminateActiveRuns("univ_demo", "wf-1", TerminationCause.DEACTIVATED, null, "en-US");

        assertEquals(0, zh.terminatedCount());
        assertTrue(zh.warning().contains("未能自动终止旧版在途实例"));
        assertEquals(0, en.terminatedCount());
        assertTrue(en.warning().contains("Could not automatically terminate in-progress deactivated workflow runs"));
        verify(http, times(6)).send(any(HttpRequest.class), any());
    }
}
