package io.ontomato.dataengine.migration;

import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.productstorage.SkillPackageValidator;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import lombok.extern.slf4j.Slf4j;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * One-time idempotent startup migration for RC databases that stored domain skill packages
 * ({@code governed_product_object.kind = 'SKILL'}) with plain UTF-8 text in {@code files[].content}.
 * Rewrites each stored text file entry to canonical Base64 bytes so every persisted skill uses the
 * single byte-based representation. Self-contained and safe to delete once RC sites have upgraded.
 */
@Slf4j
@Component
@DependsOn("governedProductStorageSchema")
public class SkillPackageBase64Migration implements DataEngineMigration {
    public static final String MIGRATION_ID = "20261211-skill-package-base64-bytes";

    private final JdbcTemplate jdbc;
    private final ObjectMapper json;

    public SkillPackageBase64Migration(JdbcTemplate jdbc, ObjectMapper mapper) {
        this.jdbc = jdbc;
        this.json = mapper.copy();
        // Legacy plain-text JSON strings can expand up to 6x when control characters are unicode-escaped.
        this.json.getFactory().setStreamReadConstraints(StreamReadConstraints.builder()
                .maxStringLength(128 * 1024 * 1024)
                .maxDocumentLength(128L * 1024 * 1024)
                .build());
    }

    @Override
    public String id() {
        return MIGRATION_ID;
    }

    @Override
    public void run() {
        record SkillRow(String domainId, String id, String definitionJson) {}

        List<SkillRow> rows = jdbc.query(
                """
                SELECT domain_id, id, definition::text AS definition_json
                FROM governed_product_object
                WHERE kind = 'SKILL'
                ORDER BY domain_id, id
                """,
                (rs, rowNum) -> new SkillRow(
                        rs.getString("domain_id"),
                        rs.getString("id"),
                        rs.getString("definition_json")));

        int converted = 0;
        int skipped = 0;
        for (SkillRow row : rows) {
            try {
                JsonNode root = json.readTree(row.definitionJson());
                if (!(root instanceof ObjectNode objectNode)) {
                    log.warn("Skipping malformed stored skill package {}/{}: definition is not a JSON object", row.domainId(), row.id());
                    skipped++;
                    continue;
                }
                JsonNode filesNode = objectNode.get("files");
                if (!(filesNode instanceof ArrayNode files) || files.isEmpty()) {
                    log.warn("Skipping malformed stored skill package {}/{}: definition.files is missing or empty", row.domainId(), row.id());
                    skipped++;
                    continue;
                }
                if (isAlreadyBase64Package(files)) {
                    skipped++;
                    continue;
                }
                for (JsonNode item : files) {
                    if (item instanceof ObjectNode fileObj && fileObj.has("content") && fileObj.get("content").isTextual()) {
                        String text = fileObj.get("content").asText();
                        String encoded = Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
                        fileObj.put("content", encoded);
                    }
                }
                String updatedJson = json.writeValueAsString(objectNode);
                jdbc.update(
                        """
                        UPDATE governed_product_object
                        SET definition = CAST(? AS jsonb), revision = revision + 1, updated_at = now()
                        WHERE domain_id = ? AND kind = 'SKILL' AND id = ?
                        """,
                        updatedJson,
                        row.domainId(),
                        row.id());
                converted++;
            } catch (Exception e) {
                throw new IllegalStateException(
                        "Failed to convert stored skill package " + row.domainId() + "/" + row.id() + " to Base64 bytes",
                        e);
            }
        }
        if (converted > 0 || skipped > 0) {
            log.info("Skill package Base64 migration completed: converted={}, skipped={}", converted, skipped);
        }
    }

    /**
     * Plain-text {@code SKILL.md} always starts with YAML frontmatter ({@code ---}) and contains
     * characters illegal in standard Base64. Require every file entry to carry canonical Base64 and
     * {@code SKILL.md} to decode to non-empty strict UTF-8 before treating a row as already migrated.
     */
    private static boolean isAlreadyBase64Package(ArrayNode files) {
        boolean hasValidSkillMd = false;
        for (JsonNode item : files) {
            if (!(item instanceof ObjectNode fileObj)
                    || fileObj.get("content") == null
                    || !fileObj.get("content").isTextual()) {
                return false;
            }
            String content = fileObj.get("content").asText();
            int decodedLength = SkillPackageValidator.canonicalBase64ByteLength(content);
            if (decodedLength < 0) {
                return false;
            }
            if ("SKILL.md".equals(fileObj.path("path").asText())) {
                if (decodedLength == 0 || SkillPackageValidator.decodeStrictUtf8(Base64.getDecoder().decode(content)) == null) {
                    return false;
                }
                hasValidSkillMd = true;
            }
        }
        return hasValidSkillMd;
    }
}
