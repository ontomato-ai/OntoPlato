package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.UUID;
import org.mockito.ArgumentCaptor;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class PlatformTaskEventControllerTest {
  @Test
  void httpEventsUseTheCloudEventIdAsTheirIdempotencyKey() throws Exception {
    var service = mock(PlatformTasks.class);
    UUID eventId = UUID.randomUUID();
    when(service.event(eq("queue-trigger"), any(), eq(eventId), eq("en"), eq(false)))
        .thenReturn(object("id", "scheduled-run"));
    var http = MockMvcBuilders.standaloneSetup(
        new PlatformTaskController(service, mock(io.ontomato.dataengine.service.LangService.class))).build();

    http.perform(post("/platform/triggers/{id}/events", "queue-trigger")
            .header("Idempotency-Key", eventId)
            .contentType(MediaType.APPLICATION_JSON)
        .content("""
            {"specversion":"1.0","id":"%s","source":"test","type":"order.created",
             "data":{"orderId":"o-1"}}
            """.formatted(eventId)))
        .andExpect(status().isAccepted())
        .andExpect(jsonPath("$.id").value("scheduled-run"));

    var payload = ArgumentCaptor.forClass(java.io.InputStream.class);
    verify(service).event(eq("queue-trigger"), payload.capture(), eq(eventId), eq("en"), eq(false));
    org.junit.jupiter.api.Assertions.assertEquals("o-1", ScheduleJson.JSON.readTree(payload.getValue()).at("/data/orderId").asText());
  }

  @Test
  void httpIngressDoesNotRequireAnExtraIdempotencyHeader() throws Exception {
    var service = mock(PlatformTasks.class);
    UUID eventId = UUID.randomUUID();
    when(service.event(eq("http-trigger"), any(), isNull(), eq("en"), eq(false)))
        .thenReturn(object("id", "scheduled-run"));
    var http = MockMvcBuilders.standaloneSetup(
        new PlatformTaskController(service, mock(io.ontomato.dataengine.service.LangService.class))).build();

    http.perform(post("/platform/triggers/{id}/events", "http-trigger")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"specversion":"1.0","id":"%s","source":"test","type":"order.created",
                 "data":{"orderId":"o-1"}}
                """.formatted(eventId)))
        .andExpect(status().isAccepted());

    var payload = ArgumentCaptor.forClass(java.io.InputStream.class);
    verify(service).event(eq("http-trigger"), payload.capture(), isNull(), eq("en"), eq(false));
    org.junit.jupiter.api.Assertions.assertEquals(eventId.toString(), ScheduleJson.JSON.readTree(payload.getValue()).path("id").asText());
  }

  @Test
  void cancelsOneTriggerRunByItsBackendId() throws Exception {
    var service = mock(PlatformTasks.class);
    UUID runId = UUID.randomUUID();
    when(service.cancel(eq("queue-trigger"), eq(runId), any(), eq("en")))
        .thenReturn(object("id", runId.toString(), "status", "cancelled"));
    var http = MockMvcBuilders.standaloneSetup(
        new PlatformTaskController(service, mock(io.ontomato.dataengine.service.LangService.class))).build();

    http.perform(post("/platform/triggers/{id}/runs/{runId}/cancel", "queue-trigger", runId)
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"reason\":\"No longer needed\"}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.status").value("cancelled"));

    verify(service).cancel(eq("queue-trigger"), eq(runId),
        argThat(value -> "No longer needed".equals(value.path("reason").asText())), eq("en"));
  }

  @Test
  void retriesOneTriggerRunWithANewIdempotencyKey() throws Exception {
    var service = mock(PlatformTasks.class);
    UUID sourceRunId = UUID.randomUUID();
    UUID retryId = UUID.randomUUID();
    when(service.retry("queue-trigger", sourceRunId, retryId, "en"))
        .thenReturn(object("id", retryId.toString(), "status", "queued"));
    var http = MockMvcBuilders.standaloneSetup(
        new PlatformTaskController(service, mock(io.ontomato.dataengine.service.LangService.class))).build();

    http.perform(post("/platform/triggers/{id}/runs/{runId}/retry", "queue-trigger", sourceRunId)
            .header("Idempotency-Key", retryId))
        .andExpect(status().isAccepted())
        .andExpect(jsonPath("$.status").value("queued"));

    verify(service).retry("queue-trigger", sourceRunId, retryId, "en");
  }
}
