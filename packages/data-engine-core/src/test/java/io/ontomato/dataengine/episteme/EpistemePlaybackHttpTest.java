package io.ontomato.dataengine.episteme;

import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

class EpistemePlaybackHttpTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final EpistemeReadService reads = mock(EpistemeReadService.class);
    private final QueryAccessService.Access access = mock(QueryAccessService.Access.class);
    private final QueryAccessService accessService = mock(QueryAccessService.class);
    private final byte[] media = "abcdefghij".getBytes(StandardCharsets.UTF_8);
    private final MockMvc mvc;

    EpistemePlaybackHttpTest() {
        when(access.user()).thenReturn(new QueryAccessService.GrantUser("reader", "domain-a"));
        when(accessService.access(any())).thenReturn(access);
        when(reads.one(access, "version", "v1")).thenReturn(JSONObject.of(
            "id", "v1", "filename", "source.mp4", "document_id", "doc", "media_ref", "media"));
        when(reads.query(eq(access), eq("passage"), any(), anyInt())).thenReturn(new JSONArray());
        when(jdbc.queryForList(contains("octet_length"), eq(Integer.class), eq("media"))).thenReturn(List.of(media.length));
        when(jdbc.queryForObject(contains("substring(bytes"), eq(byte[].class), anyInt(), anyInt(), eq("media")))
            .thenAnswer(call -> {
                int offset = (int) call.getArgument(2) - 1, count = call.getArgument(3);
                return Arrays.copyOfRange(media, offset, offset + count);
            });
        mvc = MockMvcBuilders.standaloneSetup(
            new EpistemeController(null, null, null, null, null, reads, accessService, null, jdbc, null, null)).build();
    }

    @Test void returnsOnlyTheRequestedBytesForNativePlayerSeeks() throws Exception {
        mvc.perform(get("/episteme/files/v1/playback").header("Range", "bytes=4-6"))
            .andExpect(status().isPartialContent()).andExpect(header().string("Accept-Ranges", "bytes"))
            .andExpect(header().string("Content-Range", "bytes 4-6/10")).andExpect(header().longValue("Content-Length", 3))
            .andExpect(content().contentType("video/mp4")).andExpect(content().string("efg"));
        mvc.perform(get("/episteme/files/v1/playback").header("Range", "bytes=-2"))
            .andExpect(status().isPartialContent()).andExpect(header().string("Content-Range", "bytes 8-9/10"))
            .andExpect(content().string("ij"));
        mvc.perform(get("/episteme/files/v1/playback").header("Range", "bytes=7-"))
            .andExpect(status().isPartialContent()).andExpect(content().string("hij"));
        verify(jdbc, never()).queryForObject(contains("SELECT bytes FROM"), eq(byte[].class), anyString());
    }

    @Test void metadataAndUnsatisfiableRangesNeverFetchMediaBytes() throws Exception {
        mvc.perform(head("/episteme/files/v1/playback").header("Range", "bytes=4-6"))
            .andExpect(status().isOk()).andExpect(header().longValue("Content-Length", 10)).andExpect(content().string(""));
        mvc.perform(get("/episteme/files/v1/playback").header("Range", "bytes=10-"))
            .andExpect(status().isRequestedRangeNotSatisfiable())
            .andExpect(header().string("Content-Range", "bytes */10")).andExpect(content().string(""));
        verify(jdbc, never()).queryForObject(contains("substring(bytes"), eq(byte[].class), anyInt(), anyInt(), anyString());
    }

    @Test void aRequestedRangeCannotBypassDocumentOrPassageAuthorization() throws Exception {
        when(jdbc.queryForList(contains("SELECT id,text"), eq("v1")))
            .thenReturn(List.of(Map.of("id", "restricted", "text", "hidden")));
        mvc.perform(get("/episteme/files/v1/playback").header("Range", "bytes=0-0"))
            .andExpect(status().isForbidden()).andExpect(header().doesNotExist("Content-Range"));
        when(reads.one(access, "document", "doc")).thenThrow(new ResponseStatusException(HttpStatus.NOT_FOUND));
        mvc.perform(get("/episteme/files/v1/playback").header("Range", "bytes=0-0"))
            .andExpect(status().isNotFound()).andExpect(header().doesNotExist("Content-Range"));
        verify(jdbc, never()).queryForList(contains("octet_length"), eq(Integer.class), anyString());
    }

    @ParameterizedTest
    @ValueSource(ints = {10_000, 10_001})
    void opensTheOriginalPdfWhenAllPassagesAreReadable(int count) throws Exception {
        mockPdfPassages(count, false);

        mvc.perform(get("/episteme/files/v1"))
            .andExpect(status().isOk())
            .andExpect(content().bytes(media));
    }

    @Test void keepsTheOriginalUnavailableWhenTheLastPassageIsMasked() throws Exception {
        mockPdfPassages(10_001, true);

        mvc.perform(get("/episteme/files/v1")).andExpect(status().isForbidden());
        verify(jdbc, never()).queryForObject(contains("SELECT bytes FROM"), eq(byte[].class), eq("media"));
    }

    private void mockPdfPassages(int count, boolean maskLast) {
        when(reads.one(access, "version", "v1")).thenReturn(JSONObject.of(
            "id", "v1", "filename", "source.pdf", "document_id", "doc", "media_ref", "media"));
        var stored = IntStream.range(100_000, 100_000 + count)
            .mapToObj(i -> Map.<String, Object>of("id", Integer.toString(i), "text", "passage " + i)).toList();
        when(jdbc.queryForList(contains("SELECT id,text"), eq("v1"))).thenReturn(stored);
        when(jdbc.queryForObject(contains("SELECT bytes FROM"), eq(byte[].class), eq("media"))).thenReturn(media);
        when(reads.query(eq(access), eq("passage"), any(), anyInt())).thenAnswer(call -> {
            JSONObject condition = call.getArgument(2);
            JSONArray filters = condition.getJSONArray("and");
            String after = filters == null ? "" : filters.getJSONObject(1).getString("value");
            int limit = call.getArgument(3);
            var visible = new JSONArray();
            stored.stream().filter(row -> ((String) row.get("id")).compareTo(after) > 0).limit(limit)
                .forEach(row -> visible.add(maskLast && row == stored.getLast()
                    ? JSONObject.of("id", row.get("id"), "text", "****") : row));
            return visible;
        });
    }
}
