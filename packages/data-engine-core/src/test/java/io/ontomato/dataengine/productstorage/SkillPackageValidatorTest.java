package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

class SkillPackageValidatorTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String VALID_SKILL_MD = Base64.getEncoder()
            .encodeToString("---\nname: report-skill\ndescription: Generates Word reports\n---\n# Report Skill\n"
                    .getBytes(StandardCharsets.UTF_8));

    private static ObjectNode pkg(ObjectNode... files) {
        ObjectNode def = JSON.createObjectNode();
        ArrayNode arr = def.putArray("files");
        for (ObjectNode f : files) arr.add(f);
        return def;
    }

    private static ObjectNode file(String path, String content) {
        return JSON.createObjectNode().put("path", path).put("content", content);
    }

    @Test
    void acceptsTextAndBinaryFilesEncodedAsCanonicalBase64() {
        byte[] docxBytes = new byte[] {0x50, 0x4b, 0x03, 0x04, (byte) 0xff, (byte) 0xfe, 0x00, 0x14};
        byte[] pngBytes = new byte[] {(byte) 0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a};
        ObjectNode def = pkg(
                file("SKILL.md", VALID_SKILL_MD),
                file("templates/report.docx", Base64.getEncoder().encodeToString(docxBytes)),
                file("assets/logo.png", Base64.getEncoder().encodeToString(pngBytes)),
                file("empty.txt", ""));

        assertDoesNotThrow(() -> SkillPackageValidator.validate(def));
    }

    @Test
    void enforces20MiBLimitOnDecodedRawBytesNotBase64Length() {
        // 16 MiB raw bytes becomes ~21.3 MiB Base64 (> 20 MiB string length) and MUST succeed.
        byte[] sixteenMiB = new byte[16 * 1024 * 1024];
        sixteenMiB[0] = (byte) 0x89;
        String encoded16MiB = Base64.getEncoder().encodeToString(sixteenMiB);
        assertTrue(encoded16MiB.length() > SkillPackageValidator.MAX_PACKAGE_BYTES);
        assertDoesNotThrow(() -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", VALID_SKILL_MD),
                file("templates/large.docx", encoded16MiB))));

        // Exceeding 20 MiB raw bytes MUST fail.
        byte[] overLimit = new byte[SkillPackageValidator.MAX_PACKAGE_BYTES];
        String encodedOver = Base64.getEncoder().encodeToString(overLimit);
        ResponseStatusException error = assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", VALID_SKILL_MD),
                file("templates/too-large.bin", encodedOver))));
        assertEquals(400, error.getStatusCode().value());
    }

    @Test
    void rejectsEncodingFieldNonCanonicalBase64InvalidPathsAndNonUtf8Metadata() {
        // Extra encoding field is forbidden (unique encoding, no encoding field).
        ObjectNode withEncoding = file("SKILL.md", VALID_SKILL_MD).put("encoding", "base64");
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(withEncoding)));

        // Plain-text SKILL.md is not canonical base64.
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", "---\nname: plain\ndescription: plain\n---\n"))));

        // Non-canonical trailing bits in base64 ("AB==" has non-zero low 4 bits in 'B').
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", VALID_SKILL_MD),
                file("bad.bin", "AB=="))));

        // Missing SKILL.md.
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("notes.txt", ""))));

        // Duplicate paths.
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", VALID_SKILL_MD),
                file("SKILL.md", VALID_SKILL_MD))));

        // Path traversal.
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", VALID_SKILL_MD),
                file("../escape.bin", ""))));

        // Non-UTF-8 SKILL.md is rejected.
        String nonUtf8 = Base64.getEncoder().encodeToString(new byte[] {(byte) 0xff, (byte) 0xfe});
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", nonUtf8))));

        // Non-UTF-8 ontoplato.json is rejected.
        assertThrows(ResponseStatusException.class, () -> SkillPackageValidator.validate(pkg(
                file("SKILL.md", VALID_SKILL_MD),
                file("ontoplato.json", nonUtf8))));
    }
}
