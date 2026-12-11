package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.HashSet;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

/**
 * Validates stored domain skill definitions at the Java product storage boundary.
 * Every file entry stores exact raw bytes as canonical standard Base64 (no {@code encoding} field),
 * and the 20 MiB package cap is enforced on decoded raw bytes rather than Base64 string length.
 */
public final class SkillPackageValidator {
    public static final int MAX_PACKAGE_BYTES = 20 * 1024 * 1024;
    private static final String SKILL_MD = "SKILL.md";
    private static final String ONTOPLATO_JSON = "ontoplato.json";

    private static final int[] BASE64_LOOKUP = new int[128];

    static {
        java.util.Arrays.fill(BASE64_LOOKUP, -1);
        String alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        for (int i = 0; i < alphabet.length(); i++) {
            BASE64_LOOKUP[alphabet.charAt(i)] = i;
        }
    }

    private SkillPackageValidator() {}

    /**
     * Validates canonical standard Base64 (RFC 4648: no whitespace, length divisible by 4, exact padding,
     * zeroed trailing bits) and returns the exact decoded byte length, or {@code -1} if invalid.
     */
    public static int canonicalBase64ByteLength(String encoded) {
        if (encoded == null) return -1;
        int len = encoded.length();
        if (len == 0) return 0;
        if ((len & 3) != 0) return -1;
        int pad = 0;
        if (encoded.charAt(len - 1) == '=') {
            pad = encoded.charAt(len - 2) == '=' ? 2 : 1;
        }
        int dataEnd = len - pad;
        for (int i = 0; i < dataEnd; i++) {
            char ch = encoded.charAt(i);
            if (ch >= 128 || BASE64_LOOKUP[ch] < 0) return -1;
        }
        if (pad == 2) {
            if ((BASE64_LOOKUP[encoded.charAt(len - 3)] & 0x0f) != 0) return -1;
        } else if (pad == 1) {
            if ((BASE64_LOOKUP[encoded.charAt(len - 2)] & 0x03) != 0) return -1;
        }
        return (len >> 2) * 3 - pad;
    }

    /** Validates a stored {@code SKILL} definition object before persisting it. */
    public static void validate(JsonNode definition) {
        if (definition == null || !definition.isObject() || definition.size() != 1 || !definition.has("files")) {
            throw badRequest("Domain skill definition must contain only a 'files' array.");
        }
        JsonNode files = definition.get("files");
        if (!files.isArray() || files.isEmpty()) {
            throw badRequest("Domain skill package must include at least one file.");
        }

        Set<String> seenPaths = new HashSet<>();
        long totalDecodedBytes = 0L;
        String skillMdContent = null;
        String ontoplatoJsonContent = null;

        for (JsonNode entry : files) {
            if (entry == null || !entry.isObject() || entry.size() != 2
                    || !entry.has("path") || !entry.has("content")
                    || !entry.get("path").isTextual() || !entry.get("content").isTextual()) {
                throw badRequest("Each skill file must contain only string 'path' and canonical base64 'content'.");
            }
            String filePath = entry.get("path").asText();
            if (!isValidRelativePath(filePath)) {
                throw badRequest("Invalid skill file path: " + filePath);
            }
            if (!seenPaths.add(filePath)) {
                throw badRequest("Duplicate skill file path: " + filePath);
            }
            String content = entry.get("content").asText();
            int decodedBytes = canonicalBase64ByteLength(content);
            if (decodedBytes < 0) {
                throw badRequest("Skill file content must be canonical base64: " + filePath);
            }
            totalDecodedBytes += decodedBytes;
            if (totalDecodedBytes > MAX_PACKAGE_BYTES) {
                throw badRequest("Domain skill package exceeds maximum size of " + MAX_PACKAGE_BYTES + " bytes.");
            }
            if (SKILL_MD.equals(filePath)) {
                skillMdContent = content;
            } else if (ONTOPLATO_JSON.equals(filePath)) {
                ontoplatoJsonContent = content;
            }
        }

        if (skillMdContent == null) {
            throw badRequest("Domain skill package must include SKILL.md.");
        }
        requireStrictUtf8(SKILL_MD, skillMdContent);
        if (ontoplatoJsonContent != null) {
            requireStrictUtf8(ONTOPLATO_JSON, ontoplatoJsonContent);
        }
    }

    static boolean isValidRelativePath(String path) {
        if (path == null || path.isEmpty() || path.indexOf('\\') >= 0
                || path.indexOf('\0') >= 0 || path.indexOf(':') >= 0) {
            return false;
        }
        int start = 0;
        while (true) {
            int slash = path.indexOf('/', start);
            String segment = slash < 0 ? path.substring(start) : path.substring(start, slash);
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) {
                return false;
            }
            if (slash < 0) break;
            start = slash + 1;
        }
        return true;
    }

    public static String decodeStrictUtf8(byte[] raw) {
        try {
            return StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(raw))
                    .toString();
        } catch (CharacterCodingException e) {
            return null;
        }
    }

    private static void requireStrictUtf8(String filePath, String base64Content) {
        byte[] raw = Base64.getDecoder().decode(base64Content);
        if (decodeStrictUtf8(raw) == null) {
            throw badRequest(filePath + " must be valid UTF-8.");
        }
    }

    private static ResponseStatusException badRequest(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }
}
