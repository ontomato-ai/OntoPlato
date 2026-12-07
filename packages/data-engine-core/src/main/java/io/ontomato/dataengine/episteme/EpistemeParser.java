package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import io.ontomato.dataengine.core.bean.User;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Base64;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Parses an already-authorized immutable source inside the admitted workflow Action. */
@Component
public class EpistemeParser {
    private final EpistemeAuthority authority;
    private final EpistemeReadService reads;
    private final JdbcTemplate jdbc;
    private final String workbench;
    private final String token;
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(15)).build();
    public EpistemeParser(EpistemeAuthority authority, EpistemeReadService reads, JdbcTemplate jdbc,
            @Value("${WORKBENCH_INTERNAL_URL:http://workbench:3000}") String workbench,
            @Value("${ONTOMATO_QUERY_SERVICE_TOKEN:}") String token) {
        this.authority=authority; this.reads=reads; this.jdbc=jdbc; this.workbench=workbench; this.token=token;
    }
    public void populate(User user, JSONObject body) {
        if (token.isBlank()) throw new IllegalStateException("Parser service credential is not configured");
        var access = authority.access(user);
        var document = reads.one(access, "document", body.getString("document_id"));
        var version = reads.one(access, "version", body.getString("version_id"));
        if (!document.getString("id").equals(version.getString("document_id")))
            throw new IllegalArgumentException("Version belongs to another document");
        byte[] bytes = jdbc.queryForObject("SELECT bytes FROM " + EpistemeSchema.table(user.getDomainId(), "episteme_media") + " WHERE id=?", byte[].class, version.getString("media_ref"));
        var input = JSONObject.of("bytes", Base64.getEncoder().encodeToString(bytes), "filename", version.getString("filename"),
            "id", version.getString("id"), "documentId", document.getString("id"), "spaceId", document.getString("space_id"),
            "domainId", user.getDomainId(), "fileHash", version.getString("file_hash"), "parseRevision", body.getIntValue("parse_revision"));
        var request = HttpRequest.newBuilder(URI.create(workbench.replaceAll("/$", "") + "/internal/episteme/parse"))
            .timeout(Duration.ofSeconds(240)).header("Content-Type", "application/json")
            .header("X-Episteme-Parser-Token", token).POST(HttpRequest.BodyPublishers.ofString(input.toJSONString(JSONWriter.Feature.LargeObject))).build();
        try {
            var response = http.send(request, HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() != 200) throw new IllegalStateException("Document parsing failed (HTTP " + response.statusCode() + ")");
            var result = JSONObject.parseObject(response.body());
            body.put("parser_version", result.get("parser_version")); body.put("passages", result.get("passages"));
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt(); throw new IllegalStateException("Document parsing interrupted", error);
        } catch (java.io.IOException error) { throw new IllegalStateException("Document parser unavailable", error); }
    }
}
