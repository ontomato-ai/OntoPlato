package io.ontomato.dataengine.migration;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dao.VectorResourceNaming;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Offline migration for formal vector resource tables truncated by PostgreSQL's 63-byte identifier
 * limit.
 *
 * <p>Tables shorter than 60 UTF-8 bytes cannot be produced by PostgreSQL identifier truncation and
 * are never touched. Already-hashed tables ({@code vector-h_<20hex>_<32hex>}) and 4.1.9 legacy
 * sandbox tables ({@code vector-sandbox_*}) are skipped. Empty candidate tables (0 rows) are counted
 * and left untouched.</p>
 *
 * <p>For non-empty candidate tables (60..63 UTF-8 bytes), each row's ownership is determined strictly
 * from the first segment of its {@code path} column ({@code <logicalName>/<file>}):</p>
 * <ul>
 *   <li>Single over-63-byte logical name with no malformed rows and absent target table: rename the
 *       table and its {@code vidx_*} HNSW indexes in place.</li>
 *   <li>Collided tables (two or more logical names, including a 63-byte logical name colliding with
 *       an over-63-byte one), tables containing malformed rows, or tables whose target already
 *       exists: copy resolved rows into their target tables, remove moved rows from the source
 *       table, recreate {@code vidx_*} indexes when the source had them, and drop the source table
 *       only when empty.</li>
 *   <li>Malformed rows whose {@code path} prefix cannot be resolved stay in their original table
 *       untouched and are reported in the top-level summary without blocking the upgrade.</li>
 * </ul>
 */
public final class OfflineVectorTableMigration {

	/** Smallest possible UTF-8 byte length of a 63-byte PostgreSQL-truncated identifier (4-byte char boundary). */
	static final int MIN_TRUNCATED_BYTES = VectorResourceNaming.PG_MAX_IDENTIFIER_BYTES - 3;

	private static final int MAX_UNRESOLVED_SAMPLES = 20;
	private static final int MOVE_BATCH_SIZE = 500;
	private static final Pattern VIDX_PATTERN = Pattern.compile("^vidx_[0-9a-f]{24}_(\\d+)$");

	private final JdbcTemplate jdbc;
	private final TransactionTemplate transactions;

	public OfflineVectorTableMigration(JdbcTemplate jdbc, TransactionTemplate transactions) {
		this.jdbc = jdbc;
		this.transactions = transactions;
	}

	/** Dry-run inspection without altering any table. */
	public JSONObject check() {
		return execute(false);
	}

	/** Execute renames and splits atomically per source table. */
	public JSONObject apply() {
		return execute(true);
	}

	private JSONObject execute(boolean apply) {
		List<String> allTables = VectorResourceNaming.listAllTables(jdbc);
		int scannedTables = 0;
		int alreadyHashedTables = 0;
		int skippedSandboxTables = 0;
		int emptyTables = 0;
		int unchangedTables = 0;
		int renamedTables = 0;
		int splitTables = 0;
		int droppedSourceTables = 0;
		long movedRows = 0;
		long unresolvedRows = 0;
		JSONArray tablesReport = new JSONArray();
		JSONArray unresolvedDetails = new JSONArray();

		for (String table : allTables) {
			if (VectorResourceNaming.isHashedTable(table)) {
				alreadyHashedTables++;
				continue;
			}
			if (VectorResourceNaming.isLegacySandboxTable(table)) {
				skippedSandboxTables++;
				continue;
			}
			scannedTables++;
			if (VectorResourceNaming.utf8ByteLength(table) < MIN_TRUNCATED_BYTES) {
				unchangedTables++;
				continue;
			}

			List<String> columns = tableColumns(table);
			if (!columns.contains("id") || !columns.contains("path")) {
				unchangedTables++;
				continue;
			}

			long totalRows = countRows(table);
			if (totalRows == 0) {
				emptyTables++;
				continue;
			}

			TableOutcome outcome = apply
					? transactions.execute(status -> processTable(table, columns, true))
					: processTable(table, columns, false);
			if (outcome == null) {
				unchangedTables++;
				continue;
			}

			switch (outcome.action) {
				case "unchanged" -> unchangedTables++;
				case "unchanged_with_unresolved" -> {
					unchangedTables++;
					unresolvedRows += outcome.unresolvedRows;
					tablesReport.add(outcome.toJson());
					unresolvedDetails.add(outcome.toUnresolvedDetailJson());
				}
				case "renamed" -> {
					renamedTables++;
					movedRows += outcome.movedRows;
					tablesReport.add(outcome.toJson());
				}
				case "split" -> {
					splitTables++;
					if (outcome.droppedSource) {
						droppedSourceTables++;
					}
					movedRows += outcome.movedRows;
					unresolvedRows += outcome.unresolvedRows;
					tablesReport.add(outcome.toJson());
					if (outcome.unresolvedRows > 0) {
						unresolvedDetails.add(outcome.toUnresolvedDetailJson());
					}
				}
				default -> throw new IllegalStateException("Unexpected table outcome: " + outcome.action);
			}
		}

		JSONObject report = new JSONObject();
		report.put("applied", apply);
		report.put("scannedTables", scannedTables);
		report.put("alreadyHashedTables", alreadyHashedTables);
		report.put("skippedSandboxTables", skippedSandboxTables);
		report.put("emptyTables", emptyTables);
		report.put("unchangedTables", unchangedTables);
		report.put("renamedTables", renamedTables);
		report.put("splitTables", splitTables);
		report.put("droppedSourceTables", droppedSourceTables);
		report.put("movedRows", movedRows);
		report.put("unresolvedRows", unresolvedRows);
		report.put("tables", tablesReport);
		report.put("unresolvedDetails", unresolvedDetails);
		return report;
	}

	private TableOutcome processTable(String sourceTable, List<String> sourceColumns, boolean apply) {
		if (apply) {
			jdbc.execute("LOCK TABLE " + VectorResourceNaming.quotedTable(sourceTable) + " IN EXCLUSIVE MODE");
		}
		TableScan scan = scanTable(sourceTable);
		if (scan.totalRows == 0) {
			return new TableOutcome(sourceTable, "unchanged", 0, 0, 0, 0, false, List.of(), List.of());
		}

		List<TargetGroup> groups = new ArrayList<>();
		boolean hasMovedGroup = false;
		long keptRows = 0;
		long plannedMovedRows = 0;
		for (Map.Entry<String, List<String>> entry : scan.idsByLogical.entrySet()) {
			String logical = entry.getKey();
			List<String> ids = entry.getValue();
			String target = VectorResourceNaming.physicalTable(logical);
			String domainId = VectorResourceNaming.extractDomainId(logical);
			boolean stays = target.equals(sourceTable);
			if (stays) {
				keptRows += ids.size();
			} else {
				hasMovedGroup = true;
				plannedMovedRows += ids.size();
			}
			groups.add(new TargetGroup(logical, domainId, target, ids, stays ? "keep" : "move"));
		}

		if (!hasMovedGroup) {
			if (scan.unresolvedCount == 0) {
				return new TableOutcome(sourceTable, "unchanged", scan.totalRows, 0, keptRows, 0, false, List.of(), List.of());
			}
			return new TableOutcome(sourceTable, "unchanged_with_unresolved", scan.totalRows, 0, keptRows,
					scan.unresolvedCount, false, groups, scan.unresolvedSamples);
		}

		boolean canRename = groups.size() == 1
				&& scan.unresolvedCount == 0
				&& !groups.getFirst().targetTable.equals(sourceTable)
				&& !tableExists(groups.getFirst().targetTable);

		if (canRename) {
			TargetGroup only = groups.getFirst();
			TargetGroup renamedGroup = new TargetGroup(only.logicalName, only.domainId, only.targetTable, only.ids, "rename");
			if (apply) {
				renameTableWithIndexes(sourceTable, only.targetTable);
			}
			return new TableOutcome(sourceTable, "renamed", scan.totalRows, only.ids.size(), 0, 0,
					false, List.of(renamedGroup), List.of());
		}

		boolean willDropSource = keptRows == 0 && scan.unresolvedCount == 0;
		if (apply) {
			splitTable(sourceTable, sourceColumns, groups, keptRows, scan.unresolvedCount);
		}
		return new TableOutcome(sourceTable, "split", scan.totalRows, plannedMovedRows, keptRows,
				scan.unresolvedCount, willDropSource, groups, scan.unresolvedSamples);
	}

	private TableScan scanTable(String sourceTable) {
		Map<String, List<String>> idsByLogical = new LinkedHashMap<>();
		List<UnresolvedSample> samples = new ArrayList<>();
		long[] totals = new long[2]; // [0] = totalRows, [1] = unresolvedCount
		jdbc.query("SELECT id, path FROM " + VectorResourceNaming.quotedTable(sourceTable) + " ORDER BY id", rs -> {
			totals[0]++;
			String id = rs.getString("id");
			String path = rs.getString("path");
			String logical = VectorResourceNaming.parsePathLogicalName(path);
			if (id != null && logical != null && VectorResourceNaming.pgTruncate63(logical).equals(sourceTable)) {
				idsByLogical.computeIfAbsent(logical, ignored -> new ArrayList<>()).add(id);
			} else {
				totals[1]++;
				if (samples.size() < MAX_UNRESOLVED_SAMPLES) {
					samples.add(new UnresolvedSample(id, path));
				}
			}
		});
		return new TableScan(totals[0], totals[1], idsByLogical, samples);
	}

	private void renameTableWithIndexes(String sourceTable, String targetTable) {
		List<String> existingIndexes = listVectorIndexes(sourceTable);
		jdbc.execute("ALTER TABLE " + VectorResourceNaming.quotedTable(sourceTable)
				+ " RENAME TO " + VectorResourceNaming.quotedTable(targetTable));
		for (String oldIndex : existingIndexes) {
			Matcher matcher = VIDX_PATTERN.matcher(oldIndex);
			if (!matcher.matches()) {
				continue;
			}
			int dims = Integer.parseInt(matcher.group(1));
			String newIndex = VectorResourceNaming.vectorIndexName(targetTable, dims);
			if (oldIndex.equals(newIndex)) {
				continue;
			}
			if (indexExists(newIndex)) {
				jdbc.execute("DROP INDEX IF EXISTS " + VectorResourceNaming.quotedTable(oldIndex));
			} else {
				jdbc.execute("ALTER INDEX IF EXISTS " + VectorResourceNaming.quotedTable(oldIndex)
						+ " RENAME TO " + VectorResourceNaming.quotedTable(newIndex));
			}
		}
	}

	private void splitTable(String sourceTable, List<String> sourceColumns, List<TargetGroup> groups,
			long expectedKeptRows, long expectedUnresolvedRows) {
		boolean sourceHasVectorIndex = !listVectorIndexes(sourceTable).isEmpty();
		boolean sourceHasPk = tableHasPrimaryKey(sourceTable);
		String quotedSource = VectorResourceNaming.quotedTable(sourceTable);

		for (TargetGroup group : groups) {
			if (group.targetTable.equals(sourceTable)) {
				continue;
			}
			String target = group.targetTable;
			String quotedTarget = VectorResourceNaming.quotedTable(target);
			if (!tableExists(target)) {
				jdbc.execute("CREATE TABLE " + quotedTarget
						+ " (LIKE " + quotedSource + " INCLUDING DEFAULTS INCLUDING CONSTRAINTS)");
				if (sourceHasPk) {
					jdbc.execute("ALTER TABLE " + quotedTarget + " ADD PRIMARY KEY (id)");
				}
			}

			Set<String> targetColumns = new LinkedHashSet<>(tableColumns(target));
			if (sourceColumns.contains("file_name") && !targetColumns.contains("file_name")) {
				jdbc.execute("ALTER TABLE " + quotedTarget + " ADD COLUMN IF NOT EXISTS file_name TEXT");
				targetColumns.add("file_name");
			}
			List<String> commonColumns = sourceColumns.stream()
					.filter(targetColumns::contains)
					.toList();
			if (!commonColumns.contains("id") || !commonColumns.contains("path")) {
				throw new IllegalStateException("Target vector table " + target + " lacks required id/path columns");
			}
			String columnList = commonColumns.stream()
					.map(VectorResourceNaming::quotedTable)
					.collect(Collectors.joining(", "));
			String selectColumns = commonColumns.stream()
					.map(col -> "src." + VectorResourceNaming.quotedTable(col))
					.collect(Collectors.joining(", "));

			for (int start = 0; start < group.ids.size(); start += MOVE_BATCH_SIZE) {
				List<String> batch = group.ids.subList(start, Math.min(group.ids.size(), start + MOVE_BATCH_SIZE));
				String placeholders = batch.stream().map(ignored -> "?").collect(Collectors.joining(", "));
				Object[] args = batch.toArray();
				jdbc.update(
						"INSERT INTO " + quotedTarget + " (" + columnList + ") "
								+ "SELECT " + selectColumns + " FROM " + quotedSource + " src "
								+ "WHERE src.id IN (" + placeholders + ") "
								+ "AND NOT EXISTS (SELECT 1 FROM " + quotedTarget + " dst WHERE dst.id = src.id)",
						args);
				int deleted = jdbc.update(
						"DELETE FROM " + quotedSource + " WHERE id IN (" + placeholders + ")",
						args);
				if (deleted != batch.size()) {
					throw new IllegalStateException("Expected to remove " + batch.size()
							+ " moved rows from " + sourceTable + " but removed " + deleted);
				}
			}

			if (sourceHasVectorIndex && commonColumns.contains("brief_vector")) {
				ensureTargetVectorIndexes(target);
			}
		}

		long remaining = countRows(sourceTable);
		long expectedRemaining = expectedKeptRows + expectedUnresolvedRows;
		if (remaining != expectedRemaining) {
			throw new IllegalStateException("Remaining row mismatch on " + sourceTable
					+ ": expected " + expectedRemaining + " but found " + remaining);
		}
		if (remaining == 0) {
			jdbc.execute("DROP TABLE " + quotedSource);
		} else if (sourceHasVectorIndex && sourceColumns.contains("brief_vector")) {
			ensureTargetVectorIndexes(sourceTable);
		}
	}

	private void ensureTargetVectorIndexes(String targetTable) {
		List<Integer> dimsList = jdbc.queryForList(
				"SELECT DISTINCT vector_dims(brief_vector) FROM " + VectorResourceNaming.quotedTable(targetTable)
						+ " WHERE brief_vector IS NOT NULL",
				Integer.class);
		if (dimsList == null) {
			return;
		}
		for (Integer dims : dimsList) {
			if (dims == null || dims <= 0 || dims > VectorResourceNaming.VECTOR_MAX_DIMENSIONS) {
				continue;
			}
			String indexName = VectorResourceNaming.vectorIndexName(targetTable, dims);
			if (!indexExists(indexName)) {
				jdbc.execute(VectorResourceNaming.createVectorIndexSql(targetTable, dims));
			}
		}
	}

	private List<String> tableColumns(String tableName) {
		List<String> columns = jdbc.queryForList(
				"SELECT column_name FROM information_schema.columns "
						+ "WHERE table_schema = current_schema() AND table_name = ? ORDER BY ordinal_position",
				String.class, tableName);
		return columns == null ? List.of() : columns;
	}

	private boolean tableExists(String tableName) {
		Integer count = jdbc.queryForObject(
				"SELECT count(*) FROM information_schema.tables "
						+ "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' AND table_name = ?",
				Integer.class, tableName);
		return count != null && count > 0;
	}

	private boolean tableHasPrimaryKey(String tableName) {
		Integer count = jdbc.queryForObject(
				"SELECT count(*) FROM pg_constraint c "
						+ "JOIN pg_class r ON r.oid = c.conrelid "
						+ "JOIN pg_namespace n ON n.oid = r.relnamespace "
						+ "WHERE n.nspname = current_schema() AND r.relname = ? AND c.contype = 'p'",
				Integer.class, tableName);
		return count != null && count > 0;
	}

	private List<String> listVectorIndexes(String tableName) {
		List<String> indexes = jdbc.queryForList(
				"SELECT indexname FROM pg_indexes "
						+ "WHERE schemaname = current_schema() AND tablename = ? AND indexname LIKE 'vidx\\_%' ESCAPE '\\' "
						+ "ORDER BY indexname",
				String.class, tableName);
		return indexes == null ? List.of() : indexes;
	}

	private boolean indexExists(String indexName) {
		Integer count = jdbc.queryForObject(
				"SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() AND indexname = ?",
				Integer.class, indexName);
		return count != null && count > 0;
	}

	private long countRows(String tableName) {
		Long count = jdbc.queryForObject("SELECT COUNT(*) FROM " + VectorResourceNaming.quotedTable(tableName), Long.class);
		return count == null ? 0L : count;
	}

	private record TableScan(long totalRows, long unresolvedCount, Map<String, List<String>> idsByLogical,
			List<UnresolvedSample> unresolvedSamples) {}

	private record TargetGroup(String logicalName, String domainId, String targetTable, List<String> ids, String method) {
		JSONObject toJson() {
			JSONObject obj = new JSONObject();
			obj.put("logicalName", logicalName);
			obj.put("domainId", domainId);
			obj.put("targetTable", targetTable);
			obj.put("rows", ids.size());
			obj.put("method", method);
			return obj;
		}
	}

	private record UnresolvedSample(String id, String path) {
		JSONObject toJson() {
			JSONObject obj = new JSONObject();
			obj.put("id", id);
			obj.put("path", path);
			return obj;
		}
	}

	private record TableOutcome(String sourceTable, String action, long totalRows, long movedRows, long keptRows,
			long unresolvedRows, boolean droppedSource, List<TargetGroup> targets,
			List<UnresolvedSample> unresolvedSamples) {

		JSONObject toJson() {
			JSONObject obj = new JSONObject();
			obj.put("sourceTable", sourceTable);
			obj.put("action", action);
			obj.put("totalRows", totalRows);
			obj.put("movedRows", movedRows);
			obj.put("keptRows", keptRows);
			obj.put("unresolvedRows", unresolvedRows);
			obj.put("droppedSource", droppedSource);
			JSONArray targetArray = new JSONArray();
			for (TargetGroup target : targets) {
				targetArray.add(target.toJson());
			}
			obj.put("targets", targetArray);
			JSONArray samples = new JSONArray();
			for (UnresolvedSample sample : unresolvedSamples) {
				samples.add(sample.toJson());
			}
			obj.put("unresolvedSamples", samples);
			return obj;
		}

		JSONObject toUnresolvedDetailJson() {
			JSONObject obj = new JSONObject();
			obj.put("sourceTable", sourceTable);
			obj.put("unresolvedRows", unresolvedRows);
			JSONArray samples = new JSONArray();
			for (UnresolvedSample sample : unresolvedSamples) {
				samples.add(sample.toJson());
			}
			obj.put("samples", samples);
			return obj;
		}
	}
}
