package io.ontomato.dataengine.migration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSONObject;
import com.pgvector.PGvector;
import io.ontomato.dataengine.dao.VectorResourceNaming;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Real PostgreSQL verification of {@link OfflineVectorTableMigration} across single truncated tables,
 * multi-domain and 63-byte collisions, multibyte UTF-8 truncation, {@code h_}-prefixed classes,
 * pre-existing target tables, empty candidates, legacy sandbox tables, and malformed rows.
 */
class OfflineVectorTableMigrationPostgresTest extends PostgresTestDatabase {

	private OfflineVectorTableMigration migration;

	@BeforeEach
	void setupMigration() {
		requireVectorExtension();
		migration = new OfflineVectorTableMigration(
				jdbc, new TransactionTemplate(new DataSourceTransactionManager(dataSource)));
	}

	@Test
	void migratesSingleCollidedUtf8HPrefixedAndPreexistingTablesWithoutTouchingShortEmptyOrSandboxTables() {
		// 1. Short (< 60 bytes), exact 63-byte, and short h_ tables must remain completely untouched.
		String shortTable = VectorResourceNaming.logicalName("/Doc", "files", "1001");
		createLegacyTable(shortTable, true);
		insertRow(shortTable, "r-short", shortTable + "/r-short.pdf", "/Doc", "files", "o1", "short.pdf", 1f, 0f, 0f);

		String hShortTable = VectorResourceNaming.logicalName("h_short", "files", "1001");
		createLegacyTable(hShortTable, true);
		insertRow(hShortTable, "r-hshort", hShortTable + "/r-hshort.pdf", "h_short", "files", "o2", "hs.pdf", 1f, 0f, 0f);

		// 2. Single truncated table (> 63 bytes) with existing HNSW index -> renamed in place with index renamed.
		String singleLogical = VectorResourceNaming.logicalName(
				"/SingleLongBusinessObjectClassNameForRenamePathTest123456", "attachments", "1001");
		String singleTruncated = VectorResourceNaming.pgTruncate63(singleLogical);
		String singleTarget = VectorResourceNaming.physicalTable(singleLogical);
		assertEquals(63, VectorResourceNaming.utf8ByteLength(singleTruncated));
		createLegacyTable(singleTruncated, true);
		insertRow(singleTruncated, "r-single", singleLogical + "/r-single.pdf",
				"/SingleLongBusinessObjectClassNameForRenamePathTest123456", "attachments", "o3", "s.pdf", 1f, 0f, 0f);
		String oldSingleVidx = VectorResourceNaming.vectorIndexName(singleLogical, 3);
		jdbc.execute("CREATE INDEX \"" + oldSingleVidx + "\" ON \"" + singleTruncated
				+ "\" USING hnsw ((brief_vector::halfvec(3)) halfvec_l2_ops) WHERE vector_dims(brief_vector) = 3");

		// 3. Long h_-prefixed class truncated table -> must be scanned and migrated, never skipped.
		String hLongLogical = VectorResourceNaming.logicalName(
				"h_very_long_class_name_with_h_prefix_for_migration_test_12345", "docs", "1001");
		String hLongTruncated = VectorResourceNaming.pgTruncate63(hLongLogical);
		String hLongTarget = VectorResourceNaming.physicalTable(hLongLogical);
		createLegacyTable(hLongTruncated, false);
		insertRowNoFileName(hLongTruncated, "r-hlong", hLongLogical + "/r-hlong.pdf",
				"h_very_long_class_name_with_h_prefix_for_migration_test_12345", "docs", "o4", 0f, 1f, 0f);

		// 4. Two domains collided in one 4.1.9 truncated table (without file_name column) + HNSW index -> split & drop.
		String collidedClass = "/SharedSuperLongEnterpriseEntityClassNameCollidingAcrossDomains";
		String colD1 = VectorResourceNaming.logicalName(collidedClass, "attachments", "1001");
		String colD2 = VectorResourceNaming.logicalName(collidedClass, "attachments", "1002");
		String colTruncated = VectorResourceNaming.pgTruncate63(colD1);
		assertEquals(colTruncated, VectorResourceNaming.pgTruncate63(colD2));
		String colTargetD1 = VectorResourceNaming.physicalTable(colD1);
		String colTargetD2 = VectorResourceNaming.physicalTable(colD2);
		createLegacyTable(colTruncated, false);
		insertRowNoFileName(colTruncated, "r-c1", colD1 + "/r-c1.pdf", collidedClass, "attachments", "o5", 1f, 0f, 0f);
		insertRowNoFileName(colTruncated, "r-c2", colD2 + "/r-c2.pdf", collidedClass, "attachments", "o6", 0f, 1f, 0f);
		jdbc.execute(VectorResourceNaming.createVectorIndexSql(colTruncated, 3));

		// 5. Valid 63-byte table colliding with over-63-byte table -> over-63-byte rows move out, 63-byte rows stay.
		// "vector-" (7) + "_Mix" + 41*'m' (45) + "-attr" (5) + "-10001" (6) = 63 bytes.
		String mixClass = "/Mix" + "m".repeat(41);
		String exact63Logical = VectorResourceNaming.logicalName(mixClass, "attr", "10001");
		String over63Logical = VectorResourceNaming.logicalName(mixClass, "attr", "1000199");
		assertEquals(63, VectorResourceNaming.utf8ByteLength(exact63Logical));
		assertEquals(exact63Logical, VectorResourceNaming.pgTruncate63(over63Logical));
		String over63Target = VectorResourceNaming.physicalTable(over63Logical);
		createLegacyTable(exact63Logical, true);
		insertRow(exact63Logical, "r-exact", exact63Logical + "/r-exact.pdf", mixClass, "attr", "o7", "exact.pdf", 1f, 0f, 0f);
		insertRow(exact63Logical, "r-over", over63Logical + "/r-over.pdf", mixClass, "attr", "o8", "over.pdf", 0f, 1f, 0f);

		// 6. Multibyte Chinese UTF-8 table truncated at 62 bytes -> migrated properly.
		String zhClass = "/" + "案".repeat(20);
		String zhLogical = VectorResourceNaming.logicalName(zhClass, "files", "1001");
		String zhTruncated = VectorResourceNaming.pgTruncate63(zhLogical);
		assertEquals(62, VectorResourceNaming.utf8ByteLength(zhTruncated));
		String zhTarget = VectorResourceNaming.physicalTable(zhLogical);
		createLegacyTable(zhTruncated, false);
		insertRowNoFileName(zhTruncated, "r-zh", zhLogical + "/r-zh.pdf", zhClass, "files", "o9", 0f, 0f, 1f);

		// 7. Target hashed table ALREADY exists (5.0 runtime started before offline cleanup) with file_name column.
		String preLogical = VectorResourceNaming.logicalName(
				"/PreexistingTargetClassNameLongerThanPostgresIdentifierLimit", "docs", "1001");
		String preTruncated = VectorResourceNaming.pgTruncate63(preLogical);
		String preTarget = VectorResourceNaming.physicalTable(preLogical);
		createLegacyTable(preTruncated, false);
		insertRowNoFileName(preTruncated, "r-pre-old", preLogical + "/r-pre-old.pdf",
				"/PreexistingTargetClassNameLongerThanPostgresIdentifierLimit", "docs", "o10", 1f, 0f, 0f);
		createLegacyTable(preTarget, true);
		insertRow(preTarget, "r-pre-new", preLogical + "/r-pre-new.pdf",
				"/PreexistingTargetClassNameLongerThanPostgresIdentifierLimit", "docs", "o11", "new.pdf", 0f, 1f, 0f);

		// 8. Empty 63-byte candidate table -> counted in emptyTables, left untouched.
		String emptyTable = "vector-_EmptyCandidateTableNameExact63BytesLengthTest1234567890";
		assertEquals(63, VectorResourceNaming.utf8ByteLength(emptyTable));
		createLegacyTable(emptyTable, false);

		// 9. Legacy 4.1.9 sandbox table (63 bytes) -> skipped, untouched.
		String sandboxTable = "vector-sandbox_legacy_namespace_long_table_name_63bytes_1234567";
		assertEquals(63, VectorResourceNaming.utf8ByteLength(sandboxTable));
		createLegacyTable(sandboxTable, false);
		insertRowNoFileName(sandboxTable, "r-sb", sandboxTable + "/r-sb.pdf", "sandbox_cls", "attr", "o12", 1f, 0f, 0f);

		// 10. Malformed row alongside valid over-63-byte row -> valid row moves, malformed stays without blocking.
		String brokenLogical = VectorResourceNaming.logicalName(
				"/BrokenPathMixClassNameLongerThanPostgresIdentifierLimit12345", "files", "1001");
		String brokenTruncated = VectorResourceNaming.pgTruncate63(brokenLogical);
		String brokenTarget = VectorResourceNaming.physicalTable(brokenLogical);
		createLegacyTable(brokenTruncated, false);
		insertRowNoFileName(brokenTruncated, "r-good", brokenLogical + "/r-good.pdf",
				"/BrokenPathMixClassNameLongerThanPostgresIdentifierLimit12345", "files", "o13", 1f, 0f, 0f);
		insertRowNoFileName(brokenTruncated, "r-bad", "corrupted-path-without-slash",
				"/BrokenPathMixClassNameLongerThanPostgresIdentifierLimit12345", "files", "o14", 0f, 1f, 0f);

		// Dry-run check leaves everything untouched and reports exact plan.
		JSONObject dryRun = migration.check();
		assertFalse(dryRun.getBooleanValue("applied"));
		assertEquals(1, dryRun.getIntValue("alreadyHashedTables"));
		assertEquals(1, dryRun.getIntValue("skippedSandboxTables"));
		assertEquals(1, dryRun.getIntValue("emptyTables"));
		assertEquals(3, dryRun.getIntValue("renamedTables")); // single, hLong, zh
		assertEquals(4, dryRun.getIntValue("splitTables"));   // collided, exact63+over63, preexisting, broken
		assertEquals(1, dryRun.getLongValue("unresolvedRows"));
		assertTrue(tableExists(singleTruncated));
		assertFalse(tableExists(singleTarget));

		// Apply performs renames/splits atomically.
		JSONObject applied = migration.apply();
		assertTrue(applied.getBooleanValue("applied"));
		assertEquals(1, applied.getIntValue("emptyTables"));
		assertEquals(1, applied.getIntValue("skippedSandboxTables"));
		assertEquals(3, applied.getIntValue("renamedTables"));
		assertEquals(4, applied.getIntValue("splitTables"));
		assertEquals(2, applied.getIntValue("droppedSourceTables")); // collided, preexisting
		assertEquals(1, applied.getLongValue("unresolvedRows"));
		assertEquals(1, applied.getJSONArray("unresolvedDetails").size());

		// Untouched short, h_ short, empty, and legacy sandbox tables stay byte-for-byte intact.
		assertTrue(tableExists(shortTable));
		assertEquals(List.of("r-short"), idsIn(shortTable));
		assertTrue(tableExists(hShortTable));
		assertEquals(List.of("r-hshort"), idsIn(hShortTable));
		assertTrue(tableExists(emptyTable));
		assertEquals(List.of(), idsIn(emptyTable));
		assertTrue(tableExists(sandboxTable));
		assertEquals(List.of("r-sb"), idsIn(sandboxTable));

		// Single rename + index rename.
		assertFalse(tableExists(singleTruncated));
		assertTrue(tableExists(singleTarget));
		assertEquals(List.of("r-single"), idsIn(singleTarget));
		assertEquals(List.of(VectorResourceNaming.vectorIndexName(singleTarget, 3)), vectorIndexesOn(singleTarget));

		// Long h_ class migrated.
		assertFalse(tableExists(hLongTruncated));
		assertTrue(tableExists(hLongTarget));
		assertEquals(List.of("r-hlong"), idsIn(hLongTarget));

		// Collided multi-domain split + source dropped + target HNSW indexes created.
		assertFalse(tableExists(colTruncated));
		assertEquals(List.of("r-c1"), idsIn(colTargetD1));
		assertEquals(List.of("r-c2"), idsIn(colTargetD2));
		assertEquals(List.of(VectorResourceNaming.vectorIndexName(colTargetD1, 3)), vectorIndexesOn(colTargetD1));
		assertEquals(List.of(VectorResourceNaming.vectorIndexName(colTargetD2, 3)), vectorIndexesOn(colTargetD2));

		// 63-byte valid table kept its own row; over-63-byte row moved out.
		assertTrue(tableExists(exact63Logical));
		assertEquals(List.of("r-exact"), idsIn(exact63Logical));
		assertEquals(List.of("r-over"), idsIn(over63Target));

		// Multibyte Chinese migrated.
		assertFalse(tableExists(zhTruncated));
		assertEquals(List.of("r-zh"), idsIn(zhTarget));

		// Preexisting target merged old + new rows without data loss and dropped legacy source.
		assertFalse(tableExists(preTruncated));
		assertEquals(List.of("r-pre-new", "r-pre-old"), idsIn(preTarget));

		// Malformed row stays in source table while valid row moved to target.
		assertTrue(tableExists(brokenTruncated));
		assertEquals(List.of("r-bad"), idsIn(brokenTruncated));
		assertEquals(List.of("r-good"), idsIn(brokenTarget));

		// Idempotency: re-running apply skips all already-hashed tables and moves zero rows.
		JSONObject rerun = migration.apply();
		assertEquals(0, rerun.getIntValue("renamedTables"));
		assertEquals(0, rerun.getIntValue("splitTables"));
		assertEquals(0, rerun.getLongValue("movedRows"));
		assertEquals(1, rerun.getLongValue("unresolvedRows"));
		assertEquals(8, rerun.getIntValue("alreadyHashedTables"));
	}

	private void createLegacyTable(String tableName, boolean withFileName) {
		jdbc.execute("CREATE TABLE \"" + tableName + "\" ("
				+ "id VARCHAR(64) PRIMARY KEY, "
				+ "brief TEXT, "
				+ "path VARCHAR(512), "
				+ "class_name VARCHAR(256), "
				+ "attr_name VARCHAR(256), "
				+ "object_id VARCHAR(256), "
				+ (withFileName ? "file_name TEXT, " : "")
				+ "brief_vector vector)");
	}

	private void insertRow(String table, String id, String path, String className, String attrName,
			String objectId, String fileName, float... vector) {
		jdbc.update("INSERT INTO \"" + table + "\" (id, brief, path, class_name, attr_name, object_id, file_name, brief_vector) "
						+ "VALUES (?, ?, ?, ?, ?, ?, ?, ?::vector)",
				id, "brief-" + id, path, className, attrName, objectId, fileName, new PGvector(vector));
	}

	private void insertRowNoFileName(String table, String id, String path, String className, String attrName,
			String objectId, float... vector) {
		jdbc.update("INSERT INTO \"" + table + "\" (id, brief, path, class_name, attr_name, object_id, brief_vector) "
						+ "VALUES (?, ?, ?, ?, ?, ?, ?::vector)",
				id, "brief-" + id, path, className, attrName, objectId, new PGvector(vector));
	}

	private boolean tableExists(String name) {
		Integer count = jdbc.queryForObject(
				"SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?",
				Integer.class, name);
		return count != null && count > 0;
	}

	private List<String> idsIn(String table) {
		return jdbc.queryForList("SELECT id FROM \"" + table + "\" ORDER BY id", String.class);
	}

	private List<String> vectorIndexesOn(String table) {
		return jdbc.queryForList(
				"SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND tablename = ? AND indexname LIKE 'vidx\\_%' ORDER BY 1",
				String.class, table);
	}
}
