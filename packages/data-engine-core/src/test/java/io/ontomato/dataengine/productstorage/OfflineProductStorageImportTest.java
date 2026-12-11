package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

class OfflineProductStorageImportTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final GovernedProductStore store = mock(GovernedProductStore.class);
    private final PlatformTransactionManager manager = mock(PlatformTransactionManager.class);
    private final SimpleTransactionStatus tx = new SimpleTransactionStatus();
    private final OfflineProductStorageImport importer = new OfflineProductStorageImport(
            jdbc, store, new TransactionTemplate(manager), JSON,
            List.of("regular", "analysis", "knowledge-governance", "app-builder", "ops-diagnosis"));

    OfflineProductStorageImportTest() {
        when(manager.getTransaction(any())).thenReturn(tx);
    }

    @Test
    void persistsAgentsSkillsAndReferencesIdempotentlyAndSkipsExistingPresetsAndMissingDomains(@TempDir Path dir)
            throws Exception {
        var existingPreset = new StoredRecord("d1", Kind.AGENT, "preset-existing", null, "Assistant", "ACTIVE", 1,
                "10", "", "", JSON.createObjectNode().put("kind", "regular"), List.of());
        when(store.existingDomains(List.of("d1", "missing"))).thenReturn(Set.of("d1"));
        when(store.presetAgents("d1", List.of("regular", "analysis", "knowledge-governance", "app-builder",
                "ops-diagnosis"))).thenReturn(List.of(existingPreset));
        var skillKey = new Key("d1", Kind.SKILL, "sales-guide");
        var customKey = new Key("d1", Kind.AGENT, "agent-1");
        var skillEdge = new Reference(TargetKind.SKILL, "sales-guide", "agent.skill");
        when(store.insert(eq(skillKey), isNull(), eq("Sales Guide"), eq("ACTIVE"), eq(1), anyString(), isNull(),
                isNull(), eq(true))).thenReturn(1);
        when(store.insert(eq(customKey), isNull(), eq("Sales Analyst"), eq("ACTIVE"), eq(1), anyString(), isNull(),
                isNull(), eq(true))).thenReturn(1);

        var skillMdBase64 = Base64.getEncoder().encodeToString(
                "---\nname: sales-guide\ndescription: Sales\n---\n# Sales Guide\n".getBytes(StandardCharsets.UTF_8));
        var binaryDocxBase64 = Base64.getEncoder().encodeToString(new byte[] {(byte) 0x50, 0x4b, 0x03, 0x04, (byte) 0xff, 0x00});
        var inputFile = dir.resolve("input.json");
        var reportFile = dir.resolve("report.json");
        Files.writeString(inputFile, """
                {
                  "items": [
                    {
                      "domainId": "d1",
                      "kind": "SKILL",
                      "id": "sales-guide",
                      "ownerId": null,
                      "name": "Sales Guide",
                      "status": "ACTIVE",
                      "definition": {"files": [
                        {"path": "SKILL.md", "content": "%s"},
                        {"path": "templates/report.docx", "content": "%s"}
                      ]},
                      "references": []
                    },
                    {
                      "domainId": "d1",
                      "kind": "AGENT",
                      "id": "duplicate-preset-id",
                      "ownerId": null,
                      "name": "Assistant",
                      "status": "ACTIVE",
                      "definition": {"kind": "regular"},
                      "references": []
                    },
                    {
                      "domainId": "d1",
                      "kind": "AGENT",
                      "id": "agent-1",
                      "ownerId": null,
                      "name": "Sales Analyst",
                      "status": "ACTIVE",
                      "definition": {"kind": "agent-1", "enabled": true},
                      "references": [{"targetKind": "SKILL", "targetId": "sales-guide", "usage": "agent.skill"}]
                    },
                    {
                      "domainId": "missing",
                      "kind": "AGENT",
                      "id": "orphan-1",
                      "ownerId": null,
                      "name": "Orphan",
                      "status": "ACTIVE",
                      "definition": {"kind": "orphan-1"},
                      "references": []
                    }
                  ]
                }
                """.formatted(skillMdBase64, binaryDocxBase64));

        importer.run(inputFile, reportFile);

        var result = JSON.readValue(reportFile.toFile(), OfflineProductStorageImport.Result.class);
        assertEquals(2, result.inserted());
        assertEquals(1, result.skippedExisting());
        assertEquals(List.of(new Key("missing", Kind.AGENT, "orphan-1")), result.skippedMissingDomains());
        verify(store).lockDomain("d1");
        verify(store, never()).lockDomain("missing");
        verify(store).insertReferences(skillKey, List.of());
        verify(store).insertReferences(customKey, List.of(skillEdge));
        verify(store, never()).insert(eq(new Key("d1", Kind.AGENT, "duplicate-preset-id")),
                any(), any(), any(), anyInt(), any(), any(), any(), anyBoolean());
    }

    @Test
    void rejectsNonAgentOrSkillKindsBeforeTouchingTheDatabase() {
        var input = new OfflineProductStorageImport.Input(List.of(
                new OfflineProductStorageImport.Item("d1", Kind.PANEL, "panel-1", null, "Panel", "ACTIVE",
                        JSON.createObjectNode(), List.of())));
        assertThrows(IllegalArgumentException.class, () -> importer.apply(input));
        verifyNoInteractions(store, jdbc);
    }

    @Test
    void rejectsInvalidSkillDefinitionViaSkillPackageValidatorBeforeTouchingTheDatabase() throws Exception {
        var nonBase64Skill = JSON.readTree("""
                {"files": [{"path": "SKILL.md", "content": "plain text not base64!"}]}
                """);
        var input = new OfflineProductStorageImport.Input(List.of(
                new OfflineProductStorageImport.Item("d1", Kind.SKILL, "bad-skill", null, "Bad", "ACTIVE",
                        nonBase64Skill, List.of())));
        assertThrows(ResponseStatusException.class, () -> importer.apply(input));
        verifyNoInteractions(store, jdbc);
    }
}
