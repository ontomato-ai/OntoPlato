package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.DirectoryNotEmptyException;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Set;
import java.util.function.Supplier;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;
import io.ontomato.dataengine.bean.VectorResource;
import io.ontomato.dataengine.service.ai.EmbeddingService;
import io.ontomato.dataengine.service.vector.VectorRetrievalGate;
import io.ontomato.dataengine.test.PostgresTestDatabase;

class VectorResourcePostgresBoundaryTest extends PostgresTestDatabase {
    @TempDir Path directory;
    private final Path conf = Path.of("conf");
    private boolean createdConf;

    @BeforeEach
    void prepareFileRoot() throws IOException {
        // The DAO prefixes dirName with conf/. Even a path containing ../ needs that parent to exist.
        try {
            Files.createDirectory(conf);
            createdConf = true;
        } catch (FileAlreadyExistsException existing) {
            if (!Files.isDirectory(conf)) throw existing;
        }
    }

    @AfterEach
    void removeOwnedFileRoot() throws IOException {
        if (createdConf) {
            try {
                Files.deleteIfExists(conf);
            } catch (DirectoryNotEmptyException occupied) {
                // Another test's files are not ours to remove.
            }
        }
    }

    @Test
    void clearAndClearDomainRemoveOnlyTheirTablesAndFiles() throws Exception {
        VectorResourceDao dao = wire(new VectorResourceDao());
        String relativeDirectory = conf.toAbsolutePath().relativize(directory).toString();
        assertTrue(Files.isSameFile(conf.resolve(relativeDirectory), directory), "The DAO must reach the temporary file root");
        ReflectionTestUtils.setField(dao, "dirName", relativeDirectory);
        for (String table : List.of("vector-_one-photos-d1", "vector-_two-photos-d1", "vector-_one-photos-d2")) {
            jdbc.execute("CREATE TABLE \"" + table + "\" (id TEXT)");
            jdbc.update("INSERT INTO \"" + table + "\" VALUES ('kept')");
            Files.writeString(Files.createDirectory(directory.resolve(table)).resolve("one.txt"), "kept");
        }
        dao.clear("/one", "photos", "d1");
        assertFalse(tableExists("vector-_one-photos-d1"), "clear must remove the target table");
        assertFalse(Files.exists(directory.resolve("vector-_one-photos-d1")), "clear must remove the target directory");
        assertTrue(tableExists("vector-_two-photos-d1"));
        dao.clearByDomain("d1");
        assertFalse(tableExists("vector-_two-photos-d1"));
        assertFalse(Files.exists(directory.resolve("vector-_two-photos-d1")));
        assertEquals("kept", Files.readString(directory.resolve("vector-_one-photos-d2/one.txt")));
        assertEquals("kept", jdbc.queryForObject("SELECT id FROM \"vector-_one-photos-d2\"", String.class));
    }

    @Test
    void over63ByteAndHPrefixedClassesIsolateAcrossDomainsRebuildDownloadAndCleanUp() throws Exception {
        requireVectorExtension();
        VectorResourceDao dao = wire(new VectorResourceDao());
        String relativeDirectory = conf.toAbsolutePath().relativize(directory).toString();
        ReflectionTestUtils.setField(dao, "dirName", relativeDirectory);
        EmbeddingService embeddings = mock(EmbeddingService.class);
        when(embeddings.embedding(anyString(), anyString())).thenReturn(new float[] {1f, 0f, 0f});
        VectorRetrievalGate gate = mock(VectorRetrievalGate.class);
        when(gate.read(anyString(), any())).thenAnswer(call -> call.<Supplier<?>>getArgument(1).get());
        when(gate.write(anyString(), any())).thenAnswer(call -> call.<Supplier<?>>getArgument(1).get());
        ReflectionTestUtils.setField(dao, "embeddingService", embeddings);
        ReflectionTestUtils.setField(dao, "retrievalGate", gate);
        ReflectionTestUtils.setField(dao, "transactions", new TransactionTemplate(new DataSourceTransactionManager(dataSource)));

        String longClass = "/VeryLongEnterpriseDocumentClassificationNameForTruncationTest";
        String zhLongClass = "/" + "超长中文业务对象类型名称用于验证字节截断".repeat(2);
        String hShortClass = "h_short_case";
        String hLongClass = "h_very_long_prefixed_class_name_for_truncation_isolation_check";

        VectorResource r1 = insertResource(dao, longClass, "attachments", "obj-1", "alpha domain", "alpha.pdf", "1001");
        VectorResource r2 = insertResource(dao, longClass, "attachments", "obj-2", "beta domain", "beta.pdf", "1002");
        VectorResource rZh = insertResource(dao, zhLongClass, "files", "obj-zh", "chinese text", "说明.pdf", "1001");
        VectorResource rHShort = insertResource(dao, hShortClass, "docs", "obj-hs", "short h", "hs.pdf", "1001");
        VectorResource rHLong = insertResource(dao, hLongClass, "docs", "obj-hl", "long h", "hl.pdf", "1001");
        VectorResource rHLongD2 = insertResource(dao, hLongClass, "docs", "obj-hl2", "long h d2", "hl2.pdf", "1002");

        String longLogicalD1 = VectorResourceNaming.logicalName(longClass, "attachments", "1001");
        String longPhysicalD1 = VectorResourceNaming.physicalTable(longLogicalD1);
        String longPhysicalD2 = VectorResourceNaming.physicalTable(longClass, "attachments", "1002");
        String zhPhysicalD1 = VectorResourceNaming.physicalTable(zhLongClass, "files", "1001");
        String hShortLogicalD1 = VectorResourceNaming.logicalName(hShortClass, "docs", "1001");
        String hLongLogicalD1 = VectorResourceNaming.logicalName(hLongClass, "docs", "1001");
        String hLongPhysicalD1 = VectorResourceNaming.physicalTable(hLongLogicalD1);
        String hLongPhysicalD2 = VectorResourceNaming.physicalTable(hLongClass, "docs", "1002");

        assertNotEquals(longPhysicalD1, longPhysicalD2);
        assertTrue(tableExists(longPhysicalD1));
        assertTrue(tableExists(longPhysicalD2));
        assertTrue(tableExists(zhPhysicalD1));
        assertTrue(tableExists(hShortLogicalD1));
        assertTrue(tableExists(hLongPhysicalD1));
        assertTrue(tableExists(hLongPhysicalD2));

        // Logical paths, disk directories, and download filename lookup all remain intact.
        assertTrue(r1.getPath().startsWith(longLogicalD1 + "/"));
        assertTrue(Files.isRegularFile(directory.resolve(r1.getPath())));
        String file1 = Path.of(r1.getPath()).getFileName().toString();
        assertEquals("alpha.pdf", dao.browserFile(longLogicalD1, file1).name());
        assertEquals("beta.pdf", dao.browserFile(
                VectorResourceNaming.logicalName(longClass, "attachments", "1002"),
                Path.of(r2.getPath()).getFileName().toString()).name());
        assertEquals("hl.pdf", dao.browserFile(hLongLogicalD1, Path.of(rHLong.getPath()).getFileName().toString()).name());

        // Cross-domain find is completely isolated.
        assertEquals(List.of(r1.getId()), dao.find("q", 10, longClass, "attachments", "1001").stream().map(VectorResource::getId).toList());
        assertEquals(List.of(r2.getId()), dao.find("q", 10, longClass, "attachments", "1002").stream().map(VectorResource::getId).toList());
        assertEquals(List.of(rHShort.getId()), dao.find("q", 10, hShortClass, "docs", "1001").stream().map(VectorResource::getId).toList());
        assertEquals(List.of(rHLong.getId()), dao.find("q", 10, hLongClass, "docs", "1001").stream().map(VectorResource::getId).toList());

        // Domain table listing and domain vector rebuild include short, hashed, and h_ tables for the domain only.
        assertEquals(Set.of(longPhysicalD1, zhPhysicalD1, hShortLogicalD1, hLongPhysicalD1),
                Set.copyOf(dao.listDomainTables("1001")));
        assertEquals(Set.of(longPhysicalD2, hLongPhysicalD2),
                Set.copyOf(dao.listDomainTables("1002")));

        dao.clearDomainVectors("1001");
        assertEquals(1, dao.countTablePending(longPhysicalD1));
        assertEquals(1, dao.countTablePending(hShortLogicalD1));
        assertEquals(1, dao.countTablePending(hLongPhysicalD1));
        assertEquals(0, dao.countTablePending(longPhysicalD2));
        assertEquals(0, dao.countTablePending(hLongPhysicalD2));

        // Update, deleteByObjectId, and domain cleanup target physical tables and logical directories consistently.
        dao.update(longClass, "attachments", "obj-1", file1, "updated alpha",
                new ByteArrayInputStream("updated-bytes".getBytes(StandardCharsets.UTF_8)), "1001");
        assertEquals("updated-bytes", Files.readString(directory.resolve(r1.getPath())));
        dao.deleteByObjectId(zhLongClass, "files", "obj-zh", "1001");
        assertFalse(Files.exists(directory.resolve(rZh.getPath())));
        assertEquals(0, dao.countTableRows(zhPhysicalD1));

        dao.clearByDomain("1001");
        assertEquals(List.of(), dao.listDomainTables("1001"));
        assertFalse(tableExists(longPhysicalD1));
        assertFalse(tableExists(zhPhysicalD1));
        assertFalse(tableExists(hShortLogicalD1));
        assertFalse(tableExists(hLongPhysicalD1));
        assertFalse(Files.exists(directory.resolve(longLogicalD1)));
        assertFalse(Files.exists(directory.resolve(hShortLogicalD1)));
        assertFalse(Files.exists(directory.resolve(hLongLogicalD1)));

        // Domain 1002 tables and files remain untouched.
        assertEquals(Set.of(longPhysicalD2, hLongPhysicalD2), Set.copyOf(dao.listDomainTables("1002")));
        assertTrue(Files.isRegularFile(directory.resolve(r2.getPath())));
        assertTrue(Files.isRegularFile(directory.resolve(rHLongD2.getPath())));
    }

    private static VectorResource insertResource(VectorResourceDao dao, String className, String attrName,
            String objectId, String content, String originalName, String domainId) {
        VectorResource resource = new VectorResource();
        resource.setClassName(className);
        resource.setAttrName(attrName);
        resource.setObjectId(objectId);
        resource.setContent(content);
        resource.setName(originalName);
        return dao.insert(resource, new ByteArrayInputStream(("body-" + objectId).getBytes(StandardCharsets.UTF_8)),
                "pdf", domainId);
    }

    boolean tableExists(String name) {
        return jdbc.queryForObject("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?",
                Integer.class, name) > 0;
    }
}
