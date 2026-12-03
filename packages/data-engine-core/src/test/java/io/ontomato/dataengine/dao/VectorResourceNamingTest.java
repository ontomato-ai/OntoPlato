package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.nio.charset.StandardCharsets;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.util.DigestUtils;

class VectorResourceNamingTest {

	@Test
	void namesUpTo63Utf8BytesRemainUnchangedVerbatim() {
		String shortLogical = VectorResourceNaming.logicalName("/Doc", "files", "1001");
		assertEquals("vector-_Doc-files-1001", shortLogical);
		assertEquals(shortLogical, VectorResourceNaming.physicalTable(shortLogical));
		assertEquals(shortLogical, VectorResourceNaming.physicalTable("/Doc", "files", "1001"));
		assertFalse(VectorResourceNaming.isHashedTable(shortLogical));

		// Exact 63 ASCII bytes: "vector-" (7) + "_A" + 43*'x' (45) + "-attr" (5) + "-10001" (6) = 63
		String exact63Class = "/A" + "x".repeat(43);
		String exact63 = VectorResourceNaming.logicalName(exact63Class, "attr", "10001");
		assertEquals(63, VectorResourceNaming.utf8ByteLength(exact63));
		assertEquals(exact63, VectorResourceNaming.physicalTable(exact63));
		assertFalse(VectorResourceNaming.isHashedTable(exact63));

		// Exact 63 UTF-8 bytes with Chinese characters:
		// "vector-" (7) + "_" (1) + 14*3 (42) + "-files" (6) + "-100001" (7) = 63
		String exact63Zh = VectorResourceNaming.logicalName("/" + "案".repeat(14), "files", "100001");
		assertEquals(63, VectorResourceNaming.utf8ByteLength(exact63Zh));
		assertEquals(exact63Zh, VectorResourceNaming.physicalTable(exact63Zh));

		// Index name for <= 63 byte table stays byte-for-byte identical to the historical MD5 formula.
		String expectedVidx = "vidx_"
				+ DigestUtils.md5DigestAsHex(exact63.getBytes(StandardCharsets.UTF_8)).substring(0, 24)
				+ "_1536";
		assertEquals(expectedVidx, VectorResourceNaming.vectorIndexName(exact63, 1536));
	}

	@Test
	void namesOver63Utf8BytesHashDeterministicallyIntoDistinct62ByteTables() {
		// 64 ASCII bytes -> hashed.
		String over63Class = "/A" + "x".repeat(44);
		String logicalD1 = VectorResourceNaming.logicalName(over63Class, "attr", "10001");
		String logicalD2 = VectorResourceNaming.logicalName(over63Class, "attr", "10002");
		String logicalSiblingClass = VectorResourceNaming.logicalName(over63Class + "_2", "attr", "10001");
		assertEquals(64, VectorResourceNaming.utf8ByteLength(logicalD1));

		String tableD1 = VectorResourceNaming.physicalTable(logicalD1);
		String tableD2 = VectorResourceNaming.physicalTable(logicalD2);
		String tableSibling = VectorResourceNaming.physicalTable(logicalSiblingClass);

		assertEquals("vector-h_e443169117a184f91186_c5a72c9a579baf012cf73d7e2699fe5e", tableD1);
		assertEquals(62, VectorResourceNaming.utf8ByteLength(tableD1));
		assertEquals(62, VectorResourceNaming.utf8ByteLength(tableD2));
		assertTrue(VectorResourceNaming.isHashedTable(tableD1));
		assertTrue(VectorResourceNaming.isHashedTable(tableD2));
		assertNotEquals(tableD1, tableD2, "Different domains must never share a physical table");
		assertNotEquals(tableD1, tableSibling, "Different classes sharing a 63-byte prefix must never share a table");

		// Same domain shares the 20-hex domain digest prefix; different domains do not.
		assertEquals(tableD1.substring(0, 30), tableSibling.substring(0, 30));
		assertNotEquals(tableD1.substring(0, 30), tableD2.substring(0, 30));

		// Multi-byte Chinese > 63 bytes -> hashed.
		String zhLogical = VectorResourceNaming.logicalName("/" + "案".repeat(15), "attachments", "10001");
		assertTrue(VectorResourceNaming.utf8ByteLength(zhLogical) > 63);
		String zhTable = VectorResourceNaming.physicalTable(zhLogical);
		assertEquals("vector-h_e443169117a184f91186_0b0707aee029e75781c08ea716fc3c8a", zhTable);
		assertEquals(62, VectorResourceNaming.utf8ByteLength(zhTable));
		assertTrue(VectorResourceNaming.isHashedTable(zhTable));
		assertTrue(VectorResourceNaming.tableBelongsToDomain(zhTable, "10001"));
		assertFalse(VectorResourceNaming.tableBelongsToDomain(zhTable, "10002"));
	}

	@Test
	void classesStartingWithHPrefixAreNeverMisclassifiedAsHashedTables() {
		String shortLogical = VectorResourceNaming.logicalName("h_case", "files", "1001");
		assertEquals("vector-h_case-files-1001", shortLogical);
		assertFalse(VectorResourceNaming.isHashedTable(shortLogical));
		assertEquals(shortLogical, VectorResourceNaming.physicalTable(shortLogical));
		assertTrue(VectorResourceNaming.tableBelongsToDomain(shortLogical, "1001"));
		assertFalse(VectorResourceNaming.tableBelongsToDomain(shortLogical, "1002"));
		assertTrue(VectorResourceNaming.directoryBelongsToDomain(shortLogical, "1001"));
		assertFalse(VectorResourceNaming.directoryBelongsToDomain(shortLogical, "1002"));

		String longClass = "h_" + "long_case_name_".repeat(4);
		String longLogical = VectorResourceNaming.logicalName(longClass, "attachments", "1001");
		assertTrue(VectorResourceNaming.utf8ByteLength(longLogical) > 63);
		assertFalse(VectorResourceNaming.isHashedTable(longLogical));
		String longPhysical = VectorResourceNaming.physicalTable(longLogical);
		assertEquals("vector-h_fe675fe7aaee830b6fed_3bc8f2724bff17c94cb8a553ad1262ea", longPhysical);
		assertTrue(VectorResourceNaming.isHashedTable(longPhysical));
		assertTrue(VectorResourceNaming.tableBelongsToDomain(longPhysical, "1001"));
		assertFalse(VectorResourceNaming.tableBelongsToDomain(longPhysical, "1002"));
		assertTrue(VectorResourceNaming.directoryBelongsToDomain(longLogical, "1001"));
		assertFalse(VectorResourceNaming.directoryBelongsToDomain(longLogical, "1002"));
	}

	@Test
	void runtimeDomainOwnershipDoesNotReserveSandboxPrefixAndAvoidsLikeWildcardLeaks() {
		// Runtime does not exclude vector-sandbox_* so domain cleanup removes legacy or similarly named tables.
		assertTrue(VectorResourceNaming.tableBelongsToDomain("vector-sandbox_cls-attr-1001", "1001"));
		assertTrue(VectorResourceNaming.directoryBelongsToDomain("vector-sandbox_cls-attr-1001", "1001"));
		assertTrue(VectorResourceNaming.isLegacySandboxTable("vector-sandbox_ns-cls-attr-1001"));
		assertFalse(VectorResourceNaming.isLegacySandboxTable("vector-h_abc-attr-1001"));

		// Domain boundaries: "1" must not match "21"; "_" in a domain id must not act as a SQL wildcard.
		assertFalse(VectorResourceNaming.tableBelongsToDomain("vector-_Doc-files-21", "1"));
		assertTrue(VectorResourceNaming.tableBelongsToDomain("vector-_Doc-files-1", "1"));
		assertFalse(VectorResourceNaming.tableBelongsToDomain("vector-_Doc-files-dX1", "d_1"));
		assertTrue(VectorResourceNaming.tableBelongsToDomain("vector-_Doc-files-d_1", "d_1"));

		JdbcTemplate jdbc = mock(JdbcTemplate.class);
		String longD1 = VectorResourceNaming.physicalTable("/" + "VeryLongClass".repeat(5), "docs", "1001");
		String longD2 = VectorResourceNaming.physicalTable("/" + "VeryLongClass".repeat(5), "docs", "1002");
		String hShortD1 = VectorResourceNaming.physicalTable("h_short", "docs", "1001");
		String hLongD1 = VectorResourceNaming.physicalTable("h_" + "VeryLongClass".repeat(5), "docs", "1001");
		when(jdbc.queryForList(anyString(), eq(String.class))).thenReturn(
				List.of("vector-_Doc-files-1001", "vector-_Doc-files-21001", hShortD1, longD1, hLongD1, longD2));

		assertEquals(List.of("vector-_Doc-files-1001", hShortD1, longD1, hLongD1),
				VectorResourceNaming.listDomainTables(jdbc, "1001"));
		assertEquals(List.of(longD2), VectorResourceNaming.listDomainTables(jdbc, "1002"));
	}

	@Test
	void pgTruncate63AndPathParsingMatchPostgresUtf8Truncation() {
		String ascii70 = "vector-" + "a".repeat(55) + "-attr-10";
		assertEquals(63, VectorResourceNaming.utf8ByteLength(VectorResourceNaming.pgTruncate63(ascii70)));
		assertEquals(ascii70.substring(0, 63), VectorResourceNaming.pgTruncate63(ascii70));

		// "vector-_" (8 bytes) + 18*3 (54 bytes) = 62 bytes; 19th 3-byte char would reach 65 > 63.
		String zh = "vector-_" + "案".repeat(20) + "-files-1001";
		String zhTruncated = VectorResourceNaming.pgTruncate63(zh);
		assertEquals(62, VectorResourceNaming.utf8ByteLength(zhTruncated));
		assertEquals("vector-_" + "案".repeat(18), zhTruncated);

		// 60 ASCII bytes + 4-byte emoji -> truncated at 60 bytes on codepoint boundary.
		String emoji = "vector-" + "a".repeat(53) + "\uD83D\uDE00-attr-1";
		String emojiTruncated = VectorResourceNaming.pgTruncate63(emoji);
		assertEquals(60, VectorResourceNaming.utf8ByteLength(emojiTruncated));
		assertEquals("vector-" + "a".repeat(53), emojiTruncated);

		assertEquals("vector-_Doc-files-1001",
				VectorResourceNaming.parsePathLogicalName("vector-_Doc-files-1001/uuid-1.pdf"));
		assertEquals("vector-h_case-files-1001",
				VectorResourceNaming.parsePathLogicalName("vector-h_case-files-1001/uuid-1.pdf"));
		assertNull(VectorResourceNaming.parsePathLogicalName(null));
		assertNull(VectorResourceNaming.parsePathLogicalName(""));
		assertNull(VectorResourceNaming.parsePathLogicalName("no-slash"));
		assertNull(VectorResourceNaming.parsePathLogicalName("vector-_Doc-files-1001/a/b.pdf"));
		assertNull(VectorResourceNaming.parsePathLogicalName("vector-_Doc--1001/a.pdf"));
		assertNull(VectorResourceNaming.parsePathLogicalName("other-_Doc-files-1001/a.pdf"));
		assertNull(VectorResourceNaming.parsePathLogicalName(
				VectorResourceNaming.physicalTable("/" + "VeryLongClass".repeat(5), "docs", "1001") + "/a.pdf"));
		assertThrows(IllegalArgumentException.class, () -> VectorResourceNaming.logicalName("/Doc", "a/b", "1001"));
	}
}
