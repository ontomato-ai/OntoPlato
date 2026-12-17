package io.ontomato.dataengine.dao;

import com.alibaba.fastjson2.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import com.pgvector.PGvector;
import io.ontomato.dataengine.bean.VectorResource;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.service.vector.VectorRetrievalGate;

import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component("vectorResourceDao")
public class VectorResourceDao extends BaseDao {
    /** Filesystem preparation failures are distinct from schema/DDL failures. */
    public static class ResourceDirectoryException extends IllegalStateException {
      public ResourceDirectoryException(String message, java.io.IOException cause) { super(message,cause); }
    }


	@Autowired
	private JdbcTemplate jdbcTemplate;

	@Autowired
	private EmbeddingService embeddingService;

	@Autowired
	private VectorRetrievalGate retrievalGate;

	@Autowired
	private TransactionTemplate transactions;

	private String dirName = "vectorResource";

	/** pgvector builds HNSW indexes on {@code halfvec} of at most this many dimensions. */
	static final int HNSW_MAX_DIMENSIONS = VectorResourceNaming.HNSW_MAX_DIMENSIONS;

	/** Minimum number of binary-index neighbors before exact full-vector reranking. */
	private static final int MIN_BINARY_CANDIDATES = 200;

	/** The fewest HNSW candidates a search keeps; pgvector's own default. */
	private static final int MIN_EF_SEARCH = 40;

	/** Vector indexes this process has confirmed, as {@code table#dimensions}; cleared with the table. */
	private final Set<String> ensuredIndexes = ConcurrentHashMap.newKeySet();

	/** Vector tables this process has confirmed carry the {@code file_name} column; cleared when dropped. */
	private final Set<String> ensuredFileNameColumns = ConcurrentHashMap.newKeySet();

	private String logicalName(String className, String attrName, String domainId) {
		return VectorResourceNaming.logicalName(className, attrName, domainId);
	}

	private String physicalTable(String logicalName) {
		return VectorResourceNaming.physicalTable(logicalName);
	}

	/**
	 * Compose the stored relative path of a vector resource from its file id (the last path segment,
	 * {@code id.suffix}). The {@code className} passed in must already carry the sandbox prefix when
	 * inside a sandbox (see {@link io.ontomato.dataengine.dataAdapter.DataAdapter#sandboxClassName});
	 * this method mirrors how {@link VectorResourceNaming#logicalName} and {@link #insert} form the path.
	 */
	public String generatePath(String className, String attrName, String domainId, String fileId) {
		return generatePath(className, attrName, domainId, fileId, null);
	}

	public String generatePath(String className, String attrName, String domainId, String fileId, String sandboxTable) {
		return (sandboxTable == null ? logicalName(className, attrName, domainId) : sandboxTable) + "/" + fileId;
	}

	private static String quotedTable(String tableName) {
		return VectorResourceNaming.quotedTable(tableName);
	}

	/** The text a resource is embedded with: the stored brief and every batch embedding go through it. */
	public String replace(String brief) {
		String regex = "[\\+\\-\\=\\&\\|\\>\\<!\\(\\)\\{\\}\\[\\]\\^\\\\\\\"\\~\\*\\?\\:\\/\\s]";
		String replaceBrief = brief.replaceAll(regex, "");
		return replaceBrief;
	}

	/**
	 * Make sure the table has the HNSW index searches of this dimension count use. Every path that
	 * stores a vector calls it with that vector's length, so a new table, a new generation after a
	 * rebuild and a table from before the index all get it on their next write.
	 */
	public void ensureVectorIndex(String tableName, int dimensions) {
		String key = tableName + "#" + dimensions;
		if (ensuredIndexes.contains(key)) {
			return;
		}
		VectorResourceNaming.requireSupportedDimensions(dimensions);
		String name = VectorResourceNaming.vectorIndexName(tableName, dimensions);
		Integer existing = jdbcTemplate.queryForObject(
				"SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() AND indexname = ?", Integer.class, name);
		if (existing == null || existing == 0) {
			log.info("Creating vector index {} on {} for {} dimensions", name, tableName, dimensions);
			jdbcTemplate.execute(VectorResourceNaming.createVectorIndexSql(tableName, dimensions));
		}
		ensuredIndexes.add(key);
	}

	/** Forget the confirmed indexes of a table that was dropped or whose vector indexes were dropped. */
	private void forgetVectorIndexes(String tableName) {
		ensuredIndexes.removeIf(key -> key.startsWith(tableName + "#"));
	}

	/** Forget all cached schema state for a table that was dropped. */
	private void forgetTable(String tableName) {
		forgetVectorIndexes(tableName);
		ensuredFileNameColumns.remove(tableName);
	}

	/** Make sure an existing vector table has the nullable original filename column (idempotent). */
	public void ensureFileNameColumn(String tableName) {
		if (ensuredFileNameColumns.contains(tableName)) {
			return;
		}
		jdbcTemplate.execute("ALTER TABLE " + quotedTable(tableName) + " ADD COLUMN IF NOT EXISTS file_name TEXT");
		ensuredFileNameColumns.add(tableName);
	}

	/** Every vector resource table of the current schema, across domains. */
	public List<String> listAllTables() {
		return VectorResourceNaming.listAllTables(jdbcTemplate);
	}

	/** The dimension counts of the vectors a table currently stores. */
	public List<Integer> storedDimensions(String tableName) {
		return jdbcTemplate.queryForList("SELECT DISTINCT vector_dims(brief_vector) FROM " + quotedTable(tableName)
				+ " WHERE brief_vector IS NOT NULL", Integer.class);
	}

	private float[] briefToVector(String replaceBrief, String domainId) {
		float[] embeddingResponse = embeddingService.embedding(replaceBrief, domainId);
		float[] embededVector = embeddingResponse;
		return embededVector;
	}

	private void ensureTable(String tableName) {
		jdbcTemplate.execute(
				"CREATE TABLE IF NOT EXISTS " + quotedTable(tableName) + " ("
						+ "id VARCHAR(64) PRIMARY KEY, "
						+ "brief TEXT, "
						+ "path VARCHAR(512), "
						+ "class_name VARCHAR(256), "
						+ "attr_name VARCHAR(256), "
						+ "object_id VARCHAR(256), "
						+ "file_name TEXT, "
						+ "brief_vector vector"
						+ ")");
		ensureFileNameColumn(tableName);
	}

	private Path resourceRoot() {
		return Paths.get("conf", dirName).toAbsolutePath().normalize();
	}

	private Path resolveIndexDir(String indexName) {
		Path root = resourceRoot();
		Path indexDir = root.resolve(indexName).normalize();
		if (!root.equals(indexDir.getParent())) {
			throw new IllegalArgumentException("Vector resource directory escapes resource root: " + indexName);
		}
		return indexDir;
	}

    public JSONObject planSandboxVector(String name) {
        return JSONObject.of("kind", "vector", "name", name, "logicalName", name,
            "directory", resolveIndexDir(name).toString());
    }

    public void createSandboxVector(JSONObject resource) {
        String table = resource.getString("name");
        ensureVectorTable(table, table);
    }

    public void dropRecordedVector(JSONObject resource) {
        String table = resource.getString("name");
        File directory = new File(resource.getString("directory"));
        deleteFilesInDirectory(directory);
        if (directory.exists() && !directory.delete())
            throw new IllegalStateException("Cannot delete vector directory: " + directory);
        jdbcTemplate.execute("DROP TABLE IF EXISTS " + quotedTable(table));
        forgetTable(table);
    }

    public void cleanupSandboxOrphans(String prefix, java.util.function.Predicate<String> orphan) {
        for (String table : jdbcTemplate.queryForList("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema=current_schema() AND table_type='BASE TABLE'
                AND starts_with(table_name, ?)
            """, String.class, prefix)) {
            if (table.matches(prefix + "[a-z0-9]{8}_v[0-9]{2,}") && orphan.test(table)) {
                dropRecordedVector(planSandboxVector(table));
            }
        }
    }

	/**
	 * Ensure the vector table and its file directory exist (idempotent).
	 */
	public void ensureVectorTable(String className, String attrName, String domainId) {
		String logical = logicalName(className, attrName, domainId);
		ensureVectorTable(logical, physicalTable(logical));
	}

	private void ensureVectorTable(String directoryName, String tableName) {
        Path indexDir = resolveIndexDir(directoryName);
        try { java.nio.file.Files.createDirectories(indexDir); }
        catch(java.io.IOException failure) { throw new ResourceDirectoryException("Cannot create vector resource directory: " + directoryName, failure); }
		ensureTable(tableName);
	}

	/** The suffix rule for an uploaded resource file; shared by {@link #insert} and the test-data import preflight. */
	public static boolean isValidSuffix(String suffix) {
		return suffix != null && suffix.matches("^[a-zA-Z0-9]{1,16}$");
	}

	public VectorResource insert(VectorResource vectorResource, InputStream is, String suffix, String domainId) {
		return insert(vectorResource, is, suffix, domainId, null);
	}

	/**
	 * Store one resource: its file, its brief and its vector. {@code vector} is the embedding of
	 * {@link #replace}d content computed by a batch upload inside the same write boundary; null
	 * embeds the content here.
	 */
	public VectorResource insert(VectorResource vectorResource, InputStream is, String suffix, String domainId, float[] vector) {
		return insert(vectorResource, is, suffix, domainId, vector, null);
	}

	public VectorResource insert(VectorResource vectorResource, InputStream is, String suffix, String domainId,
			float[] vector, String sandboxTable) {
		if (vectorResource.getContent() == null || vectorResource.getContent().trim().isEmpty()) {
			throw new IllegalArgumentException("content is required");
		}
		if (is != null) {
			if (!isValidSuffix(suffix)) {
				throw new IllegalArgumentException("Invalid suffix: must be 1-16 alphanumeric characters");
			}
		} else {
			suffix = "txt";
		}

		String indexName = sandboxTable == null
				? logicalName(vectorResource.getClassName(), vectorResource.getAttrName(), domainId)
				: sandboxTable;
		String tableName = sandboxTable == null ? physicalTable(indexName) : sandboxTable;
		Path indexDir = resolveIndexDir(indexName);
		String id = UUID.randomUUID().toString();
		Path filePath = indexDir.resolve(id + "." + suffix).normalize();
		if (!indexDir.equals(filePath.getParent())) {
			throw new IllegalArgumentException("Vector resource file escapes index directory: " + indexName);
		}
		File dir = indexDir.toFile();
		dir.mkdirs();
		File file = filePath.toFile();

		try {
			try (FileOutputStream fos = new FileOutputStream(file)) {
				if (is != null) {
					fos.write(is.readAllBytes());
				} else {
					fos.write(vectorResource.getContent().getBytes(StandardCharsets.UTF_8));
				}
			}

			vectorResource.setId(id);
			vectorResource.setPath(indexName + "/" + id + "." + suffix);
			vectorResource.setName(VectorResource.normalizeName(vectorResource.getName()));

			// Vector store storage
			ensureTable(tableName);

			String brief = vectorResource.getContent();
			String replaceBrief = this.replace(brief);
			vectorResource.setContent(replaceBrief);
			retrievalGate.write(domainId, () -> {
				float[] stored = vector != null ? vector : this.briefToVector(replaceBrief, domainId);
				ensureVectorIndex(tableName, stored.length);
				return jdbcTemplate.update(
					"INSERT INTO " + quotedTable(tableName) + " (id, brief, path, class_name, attr_name, object_id, file_name, brief_vector) "
						+ "VALUES (?, ?, ?, ?, ?, ?, ?, ?::vector) "
						+ "ON CONFLICT (id) DO UPDATE SET brief = EXCLUDED.brief, path = EXCLUDED.path, "
						+ "class_name = EXCLUDED.class_name, attr_name = EXCLUDED.attr_name, "
						+ "object_id = EXCLUDED.object_id, file_name = EXCLUDED.file_name, brief_vector = EXCLUDED.brief_vector",
					vectorResource.getId(), vectorResource.getContent(), vectorResource.getPath(),
					vectorResource.getClassName(), vectorResource.getAttrName(), vectorResource.getObjectId(),
					vectorResource.getName(), new PGvector(stored));
			});

			return vectorResource;
		} catch (Exception e) {
			if (file.exists()) {
				file.delete();
			}
			log.error(e.getMessage(), e);
			if (e instanceof RuntimeException re) {
				throw re;
			}
			throw new RuntimeException("Failed to insert vector resource: " + e.getMessage(), e);
		}
	}

	/**
	 * The {@code topK} resources of a class attribute nearest to the question, nearest first. The
	 * count is the caller's: no score threshold trims it.
	 */
	public List<VectorResource> find(String question, int topK, String className, String attrName, String domainId) {
		return find(question, topK, className, attrName, domainId, null);
	}

	public List<VectorResource> find(String question, int topK, String className, String attrName, String domainId,
			String sandboxTable) {
		if (topK <= 0) {
			throw new IllegalArgumentException("topK must be positive: " + topK);
		}
		String tableName = sandboxTable == null
				? VectorResourceNaming.physicalTable(className, attrName, domainId)
				: sandboxTable;
		return retrievalGate.read(domainId, () -> search(question, topK, tableName, domainId));
	}

	/** The nearest-first search of one table; its filter and ordering match the index of {@link #ensureVectorIndex}. */
	static String searchSql(String tableName, int dimensions) {
		VectorResourceNaming.requireSupportedDimensions(dimensions);
		String quoted = quotedTable(tableName);
		if (dimensions > HNSW_MAX_DIMENSIONS) {
			return "WITH candidates AS MATERIALIZED ("
					+ " SELECT id, brief, path, class_name, attr_name, object_id, file_name, brief_vector FROM " + quoted
					+ " WHERE vector_dims(brief_vector) = " + dimensions
					+ " ORDER BY binary_quantize(brief_vector)::bit(" + dimensions + ")"
					+ " <~> binary_quantize(?::vector)::bit(" + dimensions + ") LIMIT ?)"
					+ " SELECT id, brief, path, class_name, attr_name, object_id, file_name FROM candidates"
					+ " ORDER BY brief_vector <-> ?::vector LIMIT ?";
		}
		return "SELECT id, brief, path, class_name, attr_name, object_id, file_name FROM " + quoted
				+ " WHERE vector_dims(brief_vector) = " + dimensions
				+ " ORDER BY brief_vector::halfvec(" + dimensions + ") <-> (?::vector)::halfvec(" + dimensions + ")"
				+ " LIMIT ?";
	}

	private static int candidateLimit(int topK, int dimensions) {
		return dimensions > HNSW_MAX_DIMENSIONS
				? Math.max(topK, Math.max(MIN_BINARY_CANDIDATES, (int) Math.min(1000L, 10L * topK)))
				: topK;
	}

	/**
	 * Runs inside the read boundary: the query vector and the rows belong to one generation. The
	 * ordering expression and the filter match {@link #ensureVectorIndex}, so the planner uses the
	 * HNSW index; {@code hnsw.ef_search} is raised to at least {@code topK}, otherwise the index scan
	 * would return fewer rows than asked.
	 */
	private List<VectorResource> search(String question, int topK, String tableName, String domainId) {
		float[] findVector = null;
		String queryString = "";
		try {
			ensureTable(tableName);

			String replaceQuestion = this.replace(question);
			float[] embeddingResponse = embeddingService.embedding(replaceQuestion, domainId);
			findVector = embeddingResponse;
			int dimensions = findVector.length;

			queryString = searchSql(tableName, dimensions);
			String sql = queryString;
			PGvector pgVector = new PGvector(findVector);
			int candidates = candidateLimit(topK, dimensions);
			Object[] args = dimensions > HNSW_MAX_DIMENSIONS
					? new Object[] { pgVector, candidates, pgVector, topK }
					: new Object[] { pgVector, topK };
			List<VectorResource> rows = transactions.execute(status -> {
				jdbcTemplate.execute("SET LOCAL hnsw.ef_search = " + Math.max(MIN_EF_SEARCH, candidates));
				return jdbcTemplate.query(sql, (rs, rowNum) -> {
						VectorResource vectorResource = new VectorResource();
					vectorResource.setId(rs.getString("id"));
					vectorResource.setContent(rs.getString("brief"));
					vectorResource.setPath(rs.getString("path"));
					vectorResource.setClassName(rs.getString("class_name"));
					vectorResource.setAttrName(rs.getString("attr_name"));
					vectorResource.setObjectId(rs.getString("object_id"));
					vectorResource.setName(VectorResource.normalizeName(rs.getString("file_name")));
					return vectorResource;
				}, args);
			});
			log.info("Vector search of {} returned {} of top {}", tableName, rows.size(), topK);
			return rows;
		} catch (Exception e) {
			log.error("Exception:{},question:{},findVector length={},queryString:\n{}", e.getMessage(), question,
					findVector == null ? 0 : findVector.length, queryString);
			if (e instanceof RuntimeException re) {
				throw re;
			}
			throw new RuntimeException("Vector search failed: " + e.getMessage(), e);
		}
	}

	/** Historical same-domain directory aliases resolve to the current attachment registry. */
	public VectorResource.StoredFile browserFile(String indexName, String fileId) throws java.io.IOException {
		if (!VectorResourceNaming.isValidResourceDownload(indexName, fileId)
				|| VectorResourceNaming.parsePathLogicalName(indexName + "/" + fileId) == null) return null;
		Path directory = resolveIndexDir(indexName);
		if (Files.isSymbolicLink(directory)) {
			Path canonical = directory.toRealPath();
			if (!canonical.getParent().equals(resourceRoot().toRealPath())
					|| !VectorResourceNaming.directoryBelongsToDomain(canonical.getFileName().toString(),
							VectorResourceNaming.extractDomainId(indexName))) return null;
			indexName = canonical.getFileName().toString();
		}
		return storedFile(indexName, fileId, false);
	}

	/** The sandbox index, if any, is assigned by the execution's data adapter. */
	public VectorResource.StoredFile storedFile(String indexName, String fileId, boolean sandbox) {
		if (!VectorResourceNaming.isValidFileId(fileId)) return null;
		Path directory = resolveIndexDir(indexName);
		Path file = directory.resolve(fileId);
		if (Files.isSymbolicLink(directory) || !Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS)) return null;
		String table = sandbox ? indexName : physicalTable(indexName);
		String path = indexName + "/" + fileId;
		String id = fileId.substring(0, fileId.lastIndexOf('.'));
		// Older indexes may predate the optional original filename column.
		List<VectorResource.StoredFile> rows = jdbcTemplate.query(
				"SELECT class_name, attr_name, object_id, to_jsonb(v)->>'file_name' AS original_name FROM "
						+ quotedTable(table) + " v WHERE id = ? AND path = ?",
				(rs, n) -> new VectorResource.StoredFile(file.toFile(),
						VectorResource.normalizeName(rs.getString("original_name")), rs.getString("class_name"),
						rs.getString("attr_name"), rs.getString("object_id"), path), id, path);
		return rows.isEmpty() ? null : rows.get(0);
	}

	/**
	 * Delete one vector resource of this domain's class attribute: its vector table record and its file.
	 *
	 * <p>The class, attribute and path come from the API caller. The index directory must be a direct child of
	 * the vector resource root and the path a direct file of that directory, recorded for the object;
	 * anything else is rejected before any record or file is touched.</p>
	 *
	 * @param path the stored relative path ({@code indexName/id.suffix}), matching {@link VectorResource#getPath()}
	 */
	public void delete(String className, String attrName, String objectId, String path, String domainId) {
		delete(className, attrName, objectId, path, domainId, null);
	}

	public void delete(String className, String attrName, String objectId, String path, String domainId, String sandboxTable) {
		String indexName = sandboxTable == null ? logicalName(className, attrName, domainId) : sandboxTable;
		String tableName = sandboxTable == null ? physicalTable(indexName) : sandboxTable;
		Path root = resourceRoot();
		Path indexDir = root.resolve(indexName).normalize();
		Path file = root.resolve(path).normalize();
		if (!root.equals(indexDir.getParent()) || !indexDir.equals(file.getParent())) {
			throw new IllegalArgumentException("Vector resource path does not belong to " + indexName + ": " + path);
		}
		int deleted = jdbcTemplate.update("DELETE FROM " + quotedTable(tableName) + " WHERE object_id = ? AND path = ?", objectId, path);
		if (deleted == 0) {
			throw new IllegalArgumentException("Vector resource not found for object " + objectId + ": " + path);
		}
		if (!file.toFile().delete()) {
			throw new IllegalStateException("Failed to delete vector resource file: " + file.toAbsolutePath());
		}
	}

	/**
	 * Delete every vector resource of a single object for one attribute: its vector table records and files.
	 * Used by object deletion to cascade-clean the object's vector resources. Does nothing when the vector
	 * table does not exist yet.
	 */
	public void deleteByObjectId(String className, String attrName, String objectId, String domainId) {
		deleteByObjectId(className, attrName, objectId, domainId, null);
	}

	public void deleteByObjectId(String className, String attrName, String objectId, String domainId, String sandboxTable) {
		String indexName = sandboxTable == null ? logicalName(className, attrName, domainId) : sandboxTable;
		String tableName = sandboxTable == null ? physicalTable(indexName) : sandboxTable;
		String quoted = quotedTable(tableName);
		Integer cnt = jdbcTemplate.queryForObject(
				"SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?",
				Integer.class, tableName);
		if (cnt == null || cnt == 0) {
			return;
		}
		Path root = resourceRoot();
		Path indexDir = root.resolve(indexName).normalize();
		List<String> paths = jdbcTemplate.queryForList("SELECT path FROM " + quoted + " WHERE object_id = ?", String.class, objectId);
		jdbcTemplate.update("DELETE FROM " + quoted + " WHERE object_id = ?", objectId);
		for (String path : paths) {
			Path file = root.resolve(path).normalize();
			if (!root.equals(indexDir.getParent()) || !indexDir.equals(file.getParent())) {
				log.warn("Skip deleting vector file outside index dir {}: {}", indexName, path);
				continue;
			}
			if (!file.toFile().delete()) {
				log.warn("Failed to delete vector resource file: {}", file.toAbsolutePath());
			}
		}
	}

	/**
	 * Update an existing vector resource in place: rewrite its file, recompute the embedding and refresh
	 * the vector table row. The {@code className}/{@code objectId} must already carry the sandbox prefix
	 * when inside a sandbox; {@code fileId} is the last path segment ({@code id.suffix}).
	 */
	public void update(String className, String attrName, String objectId, String fileId, String content, InputStream is, String domainId) {
		update(className, attrName, objectId, fileId, content, is, domainId, null);
	}

	public void update(String className, String attrName, String objectId, String fileId, String content, InputStream is, String domainId, String sandboxTable) {
		String indexName = sandboxTable == null ? logicalName(className, attrName, domainId) : sandboxTable;
		String tableName = sandboxTable == null ? physicalTable(indexName) : sandboxTable;
		String path = indexName + "/" + fileId;
		Path root = resourceRoot();
		Path indexDir = root.resolve(indexName).normalize();
		Path file = root.resolve(path).normalize();
		if (!root.equals(indexDir.getParent()) || !indexDir.equals(file.getParent())) {
			throw new IllegalArgumentException("Vector resource path does not belong to " + indexName + ": " + path);
		}
		FileOutputStream fos = null;
		try {
			fos = new FileOutputStream(file.toFile());
			fos.write(is.readAllBytes());
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			throw new RuntimeException(e);
		} finally {
			if (fos != null) {
				try {
					fos.close();
				} catch (Exception e) {
					log.error(e.getMessage(), e);
				}
			}
		}
		String replaceBrief = this.replace(content);
		int updated = retrievalGate.write(domainId, () -> {
			float[] vector = this.briefToVector(replaceBrief, domainId);
			ensureVectorIndex(tableName, vector.length);
			return jdbcTemplate.update(
				"UPDATE " + quotedTable(tableName) + " SET brief = ?, brief_vector = ?::vector WHERE object_id = ? AND path = ?",
				replaceBrief, new PGvector(vector), objectId, path);
		});
		if (updated == 0) {
			throw new IllegalArgumentException("Vector resource not found for object " + objectId + ": " + path);
		}
	}

	public void rebuildIndex(String className, String attrName, String domainId) {
		String indexName = logicalName(className, attrName, domainId);
		String tableName = physicalTable(indexName);
		Path indexDir = resolveIndexDir(indexName);
		String quoted = quotedTable(tableName);

		log.info(">>>rebuild {} (table {})", indexName, tableName);

		jdbcTemplate.execute("DROP TABLE IF EXISTS " + quoted);
		forgetTable(tableName);
		jdbcTemplate.execute("CREATE TABLE " + quoted + " ("
				+ "id VARCHAR(64) PRIMARY KEY, "
				+ "brief TEXT, "
				+ "path VARCHAR(512), "
				+ "class_name VARCHAR(256), "
				+ "attr_name VARCHAR(256), "
				+ "object_id VARCHAR(256), "
				+ "file_name TEXT, "
				+ "brief_vector vector"
				+ ")");
		ensuredFileNameColumns.add(tableName);
		deleteFilesInDirectory(indexDir.toFile());
		indexDir.toFile().mkdirs();
		log.info("<<<rebuild {} (table {})", indexName, tableName);
	}

	/** Every vector table of this domain in the current schema: the rebuild and domain-delete scope. */
	public List<String> listDomainTables(String domainId) {
		return VectorResourceNaming.listDomainTables(jdbcTemplate, domainId);
	}

	public int countTableRows(String indexName) {
		return jdbcTemplate.queryForObject("SELECT COUNT(*) FROM " + quotedTable(indexName), Integer.class);
	}

	public int countTablePending(String indexName) {
		return jdbcTemplate.queryForObject(
				"SELECT COUNT(*) FROM " + quotedTable(indexName) + " WHERE brief_vector IS NULL", Integer.class);
	}

	/**
	 * The stored brief is the exact text the write path embedded, so the rebuild re-embeds it as is.
	 */
	public List<VectorRebuildItem> listTablePending(String indexName) {
		return jdbcTemplate.query("SELECT id, brief FROM " + quotedTable(indexName) + " WHERE brief_vector IS NULL",
				(rs, rowNum) -> new VectorRebuildItem(rs.getString("id"), rs.getString("brief")));
	}

	/**
	 * Start a new generation of the table: every vector is cleared and the indexes of the previous
	 * generation are dropped; the refill creates the index of the new dimensions.
	 */
	public void clearTableVectors(String indexName) {
		jdbcTemplate.execute("UPDATE " + quotedTable(indexName) + " SET brief_vector = NULL");
		List<String> indexes = jdbcTemplate.queryForList(
				"SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND tablename = ? AND indexname LIKE 'vidx\\_%'",
				String.class, indexName);
		for (String index : indexes) {
			jdbcTemplate.execute("DROP INDEX IF EXISTS \"" + index + "\"");
		}
		forgetVectorIndexes(indexName);
	}

	/** Fill a pending row only: a row written meanwhile keeps the vector of its newer content. */
	public void fillTableVector(String indexName, String id, float[] vector) {
		ensureVectorIndex(indexName, vector.length);
		jdbcTemplate.update("UPDATE " + quotedTable(indexName) + " SET brief_vector = ?::vector WHERE id = ? AND brief_vector IS NULL",
				new PGvector(vector), id);
	}

	public void clearDomainVectors(String domainId) {
		for (String tableName : listDomainTables(domainId)) {
			clearTableVectors(tableName);
		}
	}

	private void deleteFilesInDirectory(File dir) {
		if (!dir.isDirectory()) {
            if(dir.exists()) throw new IllegalStateException("Vector resource path is not a directory: " + dir);
			return;
		}
		File[] files = dir.listFiles();
		if (files == null) {
            throw new IllegalStateException("Cannot list vector resource directory: " + dir);
		}
		for (File file : files) {
			if (file.isFile() && !file.delete()) {
				throw new IllegalStateException("Failed to delete vector resource file: " + file.getAbsolutePath());
			}
		}
	}

	public void clear(String className, String attrName, String domainId) {
		String indexName = logicalName(className, attrName, domainId);
		clearIndex(indexName, physicalTable(indexName));
	}

	/** Drop all dynamic vector resource tables owned by this domain (DB-only; call inside transaction). */
	public void dropDomainTables(String domainId) {
		if (domainId == null || domainId.isBlank()) return;
		for (String tableName : listDomainTables(domainId)) {
			jdbcTemplate.execute("DROP TABLE IF EXISTS " + quotedTable(tableName));
			forgetTable(tableName);
		}
	}

	/** Delete all on-disk vector resource directories owned by this domain (disk-only; idempotent, call post-commit). */
	public void deleteDomainDirectories(String domainId) {
		if (domainId == null || domainId.isBlank()) return;
		File rootDir = resourceRoot().toFile();
		if (!rootDir.exists() || !rootDir.isDirectory()) return;
		File[] dirs = rootDir.listFiles();
		if (dirs == null) {
			throw new IllegalStateException("Cannot list vector resource root directory: " + rootDir.getAbsolutePath());
		}
		for (File dir : dirs) {
			if (dir.isDirectory() && VectorResourceNaming.directoryBelongsToDomain(dir.getName(), domainId)) {
				deleteIndexDirectory(resolveIndexDir(dir.getName()).toFile());
			}
		}
	}

	public void clearByDomain(String domainId) {
		dropDomainTables(domainId);
		deleteDomainDirectories(domainId);
	}

	private void clearIndex(String indexName, String tableName) {
		Path indexDir = resolveIndexDir(indexName);
		jdbcTemplate.execute("DROP TABLE IF EXISTS " + quotedTable(tableName));
		forgetTable(tableName);
		deleteIndexDirectory(indexDir.toFile());
	}

	private void deleteIndexDirectory(File dir) {
		if (!dir.exists()) return;
		deleteFilesInDirectory(dir);
		if (!dir.delete()) {
			throw new IllegalStateException("Failed to delete vector resource directory: " + dir.getAbsolutePath());
		}
	}

}
