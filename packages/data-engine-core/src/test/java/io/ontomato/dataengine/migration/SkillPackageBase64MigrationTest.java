package io.ontomato.dataengine.migration;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.SkillPackageValidator;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class SkillPackageBase64MigrationTest {
    private static final ObjectMapper JSON = new ObjectMapper();

    @Test
    @SuppressWarnings("unchecked")
    void convertsPlainTextSkillRowsToBase64AndSkipsAlreadyEncodedRows() throws Exception {
        String plainSkillMd = "---\nname: legacy-skill\ndescription: 中文技能\n---\n# 标题\n";
        String plainRef = "console.log('你好');\n";
        String plainDef = JSON.writeValueAsString(JSON.createObjectNode().set(
                "files",
                JSON.createArrayNode()
                        .add(JSON.createObjectNode().put("path", "SKILL.md").put("content", plainSkillMd))
                        .add(JSON.createObjectNode().put("path", "scripts/run.mjs").put("content", plainRef))));

        String alreadySkillMd = Base64.getEncoder().encodeToString(
                "---\nname: modern-skill\ndescription: Already base64\n---\n# Modern\n".getBytes(StandardCharsets.UTF_8));
        String alreadyBinary = Base64.getEncoder().encodeToString(new byte[] {(byte) 0x89, 0x50, 0x4e, 0x47});
        String alreadyDef = JSON.writeValueAsString(JSON.createObjectNode().set(
                "files",
                JSON.createArrayNode()
                        .add(JSON.createObjectNode().put("path", "SKILL.md").put("content", alreadySkillMd))
                        .add(JSON.createObjectNode().put("path", "assets/icon.png").put("content", alreadyBinary))));

        JdbcTemplate jdbc = mock(JdbcTemplate.class);
        when(jdbc.query(anyString(), any(RowMapper.class))).thenAnswer(inv -> {
            RowMapper<Object> mapper = inv.getArgument(1);
            List<Object> rows = new ArrayList<>();
            var rs1 = mock(java.sql.ResultSet.class);
            when(rs1.getString("domain_id")).thenReturn("dom-a");
            when(rs1.getString("id")).thenReturn("legacy-skill");
            when(rs1.getString("definition_json")).thenReturn(plainDef);
            rows.add(mapper.mapRow(rs1, 0));

            var rs2 = mock(java.sql.ResultSet.class);
            when(rs2.getString("domain_id")).thenReturn("dom-a");
            when(rs2.getString("id")).thenReturn("modern-skill");
            when(rs2.getString("definition_json")).thenReturn(alreadyDef);
            rows.add(mapper.mapRow(rs2, 1));
            return rows;
        });

        var migration = new SkillPackageBase64Migration(jdbc, JSON);
        assertEquals(SkillPackageBase64Migration.MIGRATION_ID, migration.id());
        migration.run();

        ArgumentCaptor<String> updatedJsonCaptor = ArgumentCaptor.forClass(String.class);
        verify(jdbc, times(1)).update(anyString(), updatedJsonCaptor.capture(), eq("dom-a"), eq("legacy-skill"));
        verify(jdbc, never()).update(anyString(), anyString(), eq("dom-a"), eq("modern-skill"));

        JsonNode converted = JSON.readTree(updatedJsonCaptor.getValue());
        assertDoesNotThrow(() -> SkillPackageValidator.validate(converted));
        assertEquals(
                plainSkillMd,
                new String(Base64.getDecoder().decode(converted.get("files").get(0).get("content").asText()), StandardCharsets.UTF_8));
        assertEquals(
                plainRef,
                new String(Base64.getDecoder().decode(converted.get("files").get(1).get("content").asText()), StandardCharsets.UTF_8));
    }
}
