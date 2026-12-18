package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.*;

import io.ontomato.dataengine.config.WebConfiguration;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.web.multipart.MultipartResolver;

class ActionFileLimitsAndMultipartTest {

  @Test
  void resolvesDefaultSingleFollowingTotalAndExplicitTotal() {
    ActionFileLimits defaults = ActionFileLimits.fromEnvironment(Map.of());
    assertEquals(500, defaults.maxFileMiB());
    assertEquals(500, defaults.maxTotalMiB());
    assertEquals(500L * 1024L * 1024L, defaults.maxFileBytes());
    assertEquals(500L * 1024L * 1024L, defaults.maxTotalBytes());

    ActionFileLimits singleOnly = ActionFileLimits.fromEnvironment(Map.of("ACTION_FILE_MAX_MIB", "2"));
    assertEquals(2, singleOnly.maxFileMiB());
    assertEquals(2, singleOnly.maxTotalMiB());

    ActionFileLimits independentTotal = ActionFileLimits.fromEnvironment(
        Map.of("ACTION_FILE_MAX_MIB", "2", "ACTION_FILES_TOTAL_MAX_MIB", "3"));
    assertEquals(2, independentTotal.maxFileMiB());
    assertEquals(3, independentTotal.maxTotalMiB());

    ActionFileLimits legacyTenForty = ActionFileLimits.fromEnvironment(
        Map.of("ACTION_FILE_MAX_MIB", "10", "ACTION_FILES_TOTAL_MAX_MIB", "40"));
    assertEquals(10, legacyTenForty.maxFileMiB());
    assertEquals(40, legacyTenForty.maxTotalMiB());

    ActionFileLimits upperBound = ActionFileLimits.fromEnvironment(Map.of("ACTION_FILE_MAX_MIB", "4096"));
    assertEquals(4096L * 1024L * 1024L, upperBound.maxFileBytes());
  }

  @Test
  void failsFastOnInvalidOrInconsistentEnvironmentValues() {
    assertThrows(IllegalStateException.class,
        () -> ActionFileLimits.fromEnvironment(Map.of("ACTION_FILE_MAX_MIB", "0")));
    assertThrows(IllegalStateException.class,
        () -> ActionFileLimits.fromEnvironment(Map.of("ACTION_FILE_MAX_MIB", "4097")));
    assertThrows(IllegalStateException.class,
        () -> ActionFileLimits.fromEnvironment(Map.of("ACTION_FILE_MAX_MIB", "abc")));
    assertThrows(IllegalStateException.class,
        () -> ActionFileLimits.fromEnvironment(
            Map.of("ACTION_FILE_MAX_MIB", "10", "ACTION_FILES_TOTAL_MAX_MIB", "5")));
  }

  @Test
  void streamsMultipartToTempFilesEnforcesRawByteLimitsAndCleansUpOnClose() throws Exception {
    String boundary = "----TestMultipartBoundary123";
    byte[] payload = new byte[1024 * 1024]; // exactly 1 MiB
    for (int i = 0; i < payload.length; i++) payload[i] = (byte) ((i * 17 + 3) & 0xff);

    ByteArrayOutputStream raw = new ByteArrayOutputStream();
    raw.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"id\"\r\n\r\nact-1\r\n").getBytes(StandardCharsets.UTF_8));
    raw.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"param\"\r\n\r\n{\"note\":\"ok\"}\r\n").getBytes(StandardCharsets.UTF_8));
    raw.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"fileMap\"\r\n\r\n{\"doc\":0}\r\n").getBytes(StandardCharsets.UTF_8));
    raw.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"file\"; filename=\"exact.bin\"\r\nContent-Type: application/octet-stream\r\n\r\n").getBytes(StandardCharsets.UTF_8));
    raw.write(payload);
    raw.write(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));

    ActionFileLimits oneMiB = new ActionFileLimits(1, 1);
    var messages = ActionMultipartParser.localizedMessages(key -> null);

    // Feed through a chunked InputStream returning small slices to verify boundary handling without Content-Length.
    List<Path> createdTempFiles;
    try (var parsed = ActionMultipartParser.parseStream(
        new SmallChunkInputStream(raw.toByteArray(), 37),
        "multipart/form-data; boundary=" + boundary,
        oneMiB,
        "ACTION_FILE_INVALID",
        messages)) {
      assertEquals("act-1", parsed.field("id"));
      assertEquals("{\"note\":\"ok\"}", parsed.field("param"));
      assertEquals(1, parsed.files().size());
      assertEquals(payload.length, parsed.files().get(0).size());
      assertEquals("exact.bin", parsed.files().get(0).originalFilename());
      createdTempFiles = List.copyOf(parsed.tempFiles());
      assertEquals(1, createdTempFiles.size());
      assertTrue(Files.exists(createdTempFiles.get(0)));
      try (var in = parsed.files().get(0).opener().open()) {
        assertArrayEquals(payload, in.readAllBytes());
      }
    }
    assertFalse(Files.exists(createdTempFiles.get(0)));

    // 1 MiB + 1 byte must be rejected immediately even with multipart overhead excluded.
    ByteArrayOutputStream oversized = new ByteArrayOutputStream();
    oversized.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"file\"; filename=\"big.bin\"\r\n\r\n").getBytes(StandardCharsets.UTF_8));
    oversized.write(payload);
    oversized.write(42);
    oversized.write(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));

    OwnerRefusal refused = assertThrows(OwnerRefusal.class, () -> ActionMultipartParser.parseStream(
        new ByteArrayInputStream(oversized.toByteArray()),
        "multipart/form-data; boundary=" + boundary,
        oneMiB,
        "ACTION_FILE_INVALID",
        messages));
    assertEquals("ACTION_FILE_INVALID", refused.code());
    assertTrue(refused.getMessage().contains("1 MB"), refused.getMessage());
  }

  @Test
  void isolatesActionMultipartFromServletMultipartWhileLeavingOtherEndpointsUntouched() throws Exception {
    WebConfiguration config = new WebConfiguration();
    MultipartResolver resolver = config.multipartResolver();

    MockHttpServletRequest executeReq = new MockHttpServletRequest("POST", "/action/execute");
    executeReq.setContentType("multipart/form-data; boundary=abc");
    assertFalse(resolver.isMultipart(executeReq));

    MockHttpServletRequest trialReq = new MockHttpServletRequest("POST", "/action/trial");
    trialReq.setContentType("multipart/form-data; boundary=abc");
    assertFalse(resolver.isMultipart(trialReq));

    MockHttpServletRequest otherReq = new MockHttpServletRequest("POST", "/knowledge/upload");
    otherReq.setContentType("multipart/form-data; boundary=abc");
    assertTrue(resolver.isMultipart(otherReq));

    // Action multipart filter serves query params without calling super.getParameter (which triggers Tomcat parseParts).
    AtomicBoolean underlyingParamCalled = new AtomicBoolean(false);
    MockHttpServletRequest wrappedTarget = new MockHttpServletRequest("POST", "/action/execute") {
      @Override
      public String getParameter(String name) {
        underlyingParamCalled.set(true);
        return super.getParameter(name);
      }
    };
    wrappedTarget.setContentType("multipart/form-data; boundary=abc");
    wrappedTarget.setQueryString("lang=zh-CN");
    AtomicReference<HttpServletRequest> seen = new AtomicReference<>();
    config.actionMultipartIsolationFilter().getFilter().doFilter(
        wrappedTarget,
        new MockHttpServletResponse(),
        (req, res) -> seen.set((HttpServletRequest) req));
    assertNotNull(seen.get());
    assertEquals("zh-CN", seen.get().getParameter("lang"));
    assertNull(seen.get().getParameter("tk"));
    assertFalse(underlyingParamCalled.get());

    // Non-multipart /action/execute requests are not wrapped so form-urlencoded callers remain untouched.
    MockHttpServletRequest formReq = new MockHttpServletRequest("POST", "/action/execute");
    formReq.setContentType("application/x-www-form-urlencoded");
    AtomicReference<HttpServletRequest> seenForm = new AtomicReference<>();
    config.actionMultipartIsolationFilter().getFilter().doFilter(
        formReq,
        new MockHttpServletResponse(),
        (req, res) -> seenForm.set((HttpServletRequest) req));
    assertSame(formReq, seenForm.get());
  }

  private static final class SmallChunkInputStream extends InputStream {
    private final byte[] data;
    private final int maxChunk;
    private int pos;

    SmallChunkInputStream(byte[] data, int maxChunk) {
      this.data = data;
      this.maxChunk = maxChunk;
    }

    @Override
    public int read() {
      return pos < data.length ? (data[pos++] & 0xff) : -1;
    }

    @Override
    public int read(byte[] b, int off, int len) {
      if (pos >= data.length) return -1;
      int n = Math.min(Math.min(len, maxChunk), data.length - pos);
      System.arraycopy(data, pos, b, off, n);
      pos += n;
      return n;
    }
  }
}
