package io.ontomato.dataengine.dao;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.regex.Pattern;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.util.DigestUtils;

/**
 * Single source of truth for formal vector resource logical names, PostgreSQL physical table names,
 * domain ownership predicates, and HNSW index names.
 *
 * <p>Logical names always keep the form {@code vector-<class>-<attr>-<domain>} regardless of length
 * so on-disk directories, stored {@code path} prefixes, business-database JSON references, and
 * download URLs never change. When a logical name fits within PostgreSQL's 63-byte identifier limit
 * (UTF-8), the physical table name equals the logical name verbatim; only names exceeding 63 UTF-8
 * bytes map deterministically to {@code vector-h_<sha256(domain)[0..20]>_<sha256(logical)[0..32]>}.</p>
 */
public final class VectorResourceNaming {

	/** PostgreSQL identifier limit ({@code NAMEDATALEN - 1}) in UTF-8 bytes. */
	public static final int PG_MAX_IDENTIFIER_BYTES = 63;

	/** pgvector builds HNSW indexes on {@code halfvec} of at most this many dimensions. */
	public static final int HNSW_MAX_DIMENSIONS = 4000;

	/** pgvector's maximum stored vector width. */
	public static final int VECTOR_MAX_DIMENSIONS = 16000;

	static final String FORMAL_PREFIX = "vector-";
	static final String HASHED_PREFIX = "vector-h_";
	static final String LEGACY_SANDBOX_PREFIX = "vector-sandbox_";

	private static final int DOMAIN_HASH_LENGTH = 20;
	private static final int LOGICAL_HASH_LENGTH = 32;

	private static final Pattern HASHED_TABLE_PATTERN =
			Pattern.compile("^vector-h_[0-9a-f]{20}_[0-9a-f]{32}$");
	private static final Pattern RESOURCE_INDEX_PATTERN =
			Pattern.compile("vector-[^/\\\\]+");
	private static final Pattern RESOURCE_FILE_PATTERN =
			Pattern.compile("[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+");

	private VectorResourceNaming() {}

	/**
	 * Build the logical vector resource name shared by disk directories, stored {@code path} prefixes,
	 * and download URLs.
	 */
	public static String logicalName(String className, String attrName, String domainId) {
		validateSegment("className", className, true);
		validateSegment("attrName", attrName, false);
		validateSegment("domainId", domainId, false);
		return FORMAL_PREFIX + className.replace("/", "_") + "-" + attrName + "-" + domainId;
	}

	/** Compute the PostgreSQL physical table name from class, attribute, and domain. */
	public static String physicalTable(String className, String attrName, String domainId) {
		return physicalTable(logicalName(className, attrName, domainId));
	}

	/**
	 * Map a formal logical vector resource name to its PostgreSQL physical table name.
	 *
	 * <p>Logical names of at most 63 UTF-8 bytes are returned verbatim. Names exceeding 63 UTF-8 bytes
	 * map deterministically to a 62-byte lowercase ASCII identifier carrying both the domain digest and
	 * the full logical-name digest.</p>
	 */
	public static String physicalTable(String logicalName) {
		if (logicalName == null || logicalName.isEmpty()) {
			throw new IllegalArgumentException("Vector resource logical name is required");
		}
		if (utf8ByteLength(logicalName) <= PG_MAX_IDENTIFIER_BYTES) {
			return logicalName;
		}
		String domainId = extractDomainId(logicalName);
		return hashedTableName(domainId, logicalName);
	}

	/** True only for physical table names produced by the over-63-byte hash format. */
	public static boolean isHashedTable(String tableName) {
		return tableName != null && HASHED_TABLE_PATTERN.matcher(tableName).matches();
	}

	/**
	 * True for 4.1.9 legacy sandbox vector tables ({@code vector-sandbox_...}). Used only by the
	 * offline upgrade migration to stay aligned with the 4.1.9 upgrade catalogue; 5.0 runtime sandboxes
	 * use {@code ot_sb_...} and do not reserve any {@code vector-} class prefix.
	 */
	public static boolean isLegacySandboxTable(String tableName) {
		return tableName != null && tableName.startsWith(LEGACY_SANDBOX_PREFIX);
	}

	/** Validate the path variables of {@code GET /vectorResource/resource/{indexName}/{fileName}}. */
	public static boolean isValidResourceDownload(String indexName, String fileName) {
		return indexName != null && fileName != null
				&& RESOURCE_INDEX_PATTERN.matcher(indexName).matches()
				&& isValidFileId(fileName);
	}

	public static boolean isValidFileId(String fileId) {
		return fileId != null && RESOURCE_FILE_PATTERN.matcher(fileId).matches();
	}

	/**
	 * Single domain-ownership rule for physical vector tables in PostgreSQL.
	 *
	 * <p>Tables matching the exact 62-byte hashed format are matched by their domain digest prefix; all
	 * other {@code vector-} tables (including classes whose names start with {@code h_}) are matched by
	 * their {@code -<domainId>} suffix.</p>
	 */
	public static boolean tableBelongsToDomain(String tableName, String domainId) {
		if (tableName == null || domainId == null || domainId.isBlank()) {
			return false;
		}
		if (isHashedTable(tableName)) {
			return tableName.startsWith(domainHashPrefix(domainId));
		}
		return tableName.startsWith(FORMAL_PREFIX) && tableName.endsWith("-" + domainId);
	}

	/**
	 * Single domain-ownership rule for on-disk vector resource directories. Directories always use the
	 * untruncated logical name, never the hashed physical table name.
	 */
	public static boolean directoryBelongsToDomain(String dirName, String domainId) {
		if (dirName == null || domainId == null || domainId.isBlank()) {
			return false;
		}
		return dirName.startsWith(FORMAL_PREFIX) && dirName.endsWith("-" + domainId);
	}

	/** List every formal vector resource base table in the current PostgreSQL schema. */
	public static List<String> listAllTables(JdbcTemplate jdbc) {
		List<String> tables = jdbc.queryForList(
				"SELECT table_name FROM information_schema.tables "
						+ "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
						+ "AND table_name LIKE 'vector-%' ORDER BY table_name",
				String.class);
		return tables == null ? List.of() : tables;
	}

	/** List every formal vector table (both short and hashed long names) owned by {@code domainId}. */
	public static List<String> listDomainTables(JdbcTemplate jdbc, String domainId) {
		if (domainId == null || domainId.isBlank()) {
			return List.of();
		}
		List<String> matched = new ArrayList<>();
		for (String tableName : listAllTables(jdbc)) {
			if (tableBelongsToDomain(tableName, domainId)) {
				matched.add(tableName);
			}
		}
		return matched;
	}

	/** Quote a PostgreSQL identifier safely. */
	public static String quotedTable(String tableName) {
		return "\"" + tableName.replace("\"", "\"\"") + "\"";
	}

	/**
	 * Deterministic HNSW index name for one physical vector table and dimension count.
	 * For tables of at most 63 bytes the physical name equals the logical name, so existing index names
	 * remain byte-for-byte identical.
	 */
	public static String vectorIndexName(String tableName, int dimensions) {
		return "vidx_" + DigestUtils.md5DigestAsHex(tableName.getBytes(StandardCharsets.UTF_8)).substring(0, 24)
				+ "_" + dimensions;
	}

	/** Reject vector widths pgvector cannot store before any DDL or search SQL runs. */
	public static void requireSupportedDimensions(int dimensions) {
		if (dimensions <= 0 || dimensions > VECTOR_MAX_DIMENSIONS) {
			throw new IllegalArgumentException("Unsupported vector dimensions: " + dimensions);
		}
	}

	/** Build the idempotent partial HNSW index DDL for a physical vector table and dimension count. */
	public static String createVectorIndexSql(String tableName, int dimensions) {
		requireSupportedDimensions(dimensions);
		String name = vectorIndexName(tableName, dimensions);
		boolean binary = dimensions > HNSW_MAX_DIMENSIONS;
		String expression = binary
				? "binary_quantize(brief_vector)::bit(" + dimensions + ")"
				: "brief_vector::halfvec(" + dimensions + ")";
		return "CREATE INDEX IF NOT EXISTS \"" + name + "\" ON " + quotedTable(tableName)
				+ " USING hnsw ((" + expression + ") " + (binary ? "bit_hamming_ops" : "halfvec_l2_ops") + ")"
				+ " WHERE vector_dims(brief_vector) = " + dimensions;
	}

	/** UTF-8 encoded length of {@code value}, matching PostgreSQL's {@code octet_length}. */
	public static int utf8ByteLength(String value) {
		return value.getBytes(StandardCharsets.UTF_8).length;
	}

	/**
	 * Truncate an identifier to at most 63 UTF-8 bytes on a UTF-8 codepoint boundary, matching
	 * PostgreSQL's {@code truncate_identifier} / {@code pg_mbcliplen} behavior for double-quoted names.
	 */
	public static String pgTruncate63(String identifier) {
		if (identifier == null) {
			return null;
		}
		if (utf8ByteLength(identifier) <= PG_MAX_IDENTIFIER_BYTES) {
			return identifier;
		}
		int bytes = 0;
		int end = 0;
		while (end < identifier.length()) {
			int codePoint = identifier.codePointAt(end);
			int cpBytes = utf8CodePointLength(codePoint);
			if (bytes + cpBytes > PG_MAX_IDENTIFIER_BYTES) {
				break;
			}
			bytes += cpBytes;
			end += Character.charCount(codePoint);
		}
		return identifier.substring(0, end);
	}

	/**
	 * Parse the logical vector resource name from a stored {@code path} ({@code <logicalName>/<file>}).
	 * Returns {@code null} when the path is missing, malformed, or does not represent a formal vector
	 * logical name.
	 */
	public static String parsePathLogicalName(String path) {
		if (path == null || path.isEmpty() || path.indexOf('\\') >= 0 || path.indexOf('\0') >= 0) {
			return null;
		}
		int slash = path.indexOf('/');
		if (slash <= 0 || slash >= path.length() - 1 || path.indexOf('/', slash + 1) >= 0) {
			return null;
		}
		String prefix = path.substring(0, slash);
		String fileName = path.substring(slash + 1);
		if (fileName.isBlank() || ".".equals(fileName) || "..".equals(fileName)) {
			return null;
		}
		if (!isFormalLogicalName(prefix)) {
			return null;
		}
		return prefix;
	}

	/** Extract the trailing domain ID segment from a formal logical vector name. */
	public static String extractDomainId(String logicalName) {
		if (!isFormalLogicalName(logicalName)) {
			throw new IllegalArgumentException("Invalid formal vector logical name: " + logicalName);
		}
		return logicalName.substring(logicalName.lastIndexOf('-') + 1);
	}

	private static boolean isFormalLogicalName(String name) {
		if (name == null || !name.startsWith(FORMAL_PREFIX)
				|| isHashedTable(name)
				|| name.indexOf('/') >= 0 || name.indexOf('\\') >= 0 || name.indexOf('\0') >= 0) {
			return false;
		}
		String body = name.substring(FORMAL_PREFIX.length());
		int firstDash = body.indexOf('-');
		int lastDash = body.lastIndexOf('-');
		if (firstDash <= 0 || lastDash <= firstDash + 1 || lastDash >= body.length() - 1) {
			return false;
		}
		String classPart = body.substring(0, firstDash);
		String attrPart = body.substring(firstDash + 1, lastDash);
		String domain = body.substring(lastDash + 1);
		if (classPart.isBlank() || ".".equals(classPart) || "..".equals(classPart) || attrPart.isBlank()) {
			return false;
		}
		return !domain.isBlank() && !".".equals(domain) && !"..".equals(domain);
	}

	private static String hashedTableName(String domainId, String logicalName) {
		return domainHashPrefix(domainId) + sha256Hex(logicalName).substring(0, LOGICAL_HASH_LENGTH);
	}

	private static String domainHashPrefix(String domainId) {
		return HASHED_PREFIX + sha256Hex(domainId).substring(0, DOMAIN_HASH_LENGTH) + "_";
	}

	private static String sha256Hex(String value) {
		try {
			byte[] digest = MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
			return HexFormat.of().formatHex(digest);
		} catch (NoSuchAlgorithmException unreachable) {
			throw new IllegalStateException("SHA-256 unavailable", unreachable);
		}
	}

	private static int utf8CodePointLength(int codePoint) {
		if (codePoint <= 0x7F) return 1;
		if (codePoint <= 0x7FF) return 2;
		if (codePoint <= 0xFFFF) return 3;
		return 4;
	}

	private static void validateSegment(String label, String value, boolean allowSlash) {
		if (value == null || value.isBlank()) {
			throw new IllegalArgumentException(label + " is required");
		}
		if (value.indexOf('\\') >= 0 || value.indexOf('\0') >= 0 || (!allowSlash && value.indexOf('/') >= 0)) {
			throw new IllegalArgumentException("Invalid " + label + ": " + value);
		}
		if (".".equals(value) || "..".equals(value)) {
			throw new IllegalArgumentException("Invalid " + label + ": " + value);
		}
	}
}
