package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.parse;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.schedules.TriggerUpgrade.TaskKey;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import javax.sql.DataSource;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class TriggerUpgradeReferencesTest {
  @Test
  void mapsTypedReferencesButDoesNotReplaceOpaqueText() {
    var data = parse("""
        {"panelId":"builtin-product-ontology-triggers",
         "inputs":{"selected":{"literal":{"className":"platform:ScheduledTask","primaryKey":"old"}},
                   "other":{"literal":"platform:ScheduledTask~old"}},
         "title":"builtin-product-ontology-triggers", "help":"platform:ScheduledTask~old",
         "members":{"save":{"operation":"platform:ScheduledTask.save"},"create":{"operation":"platform:ScheduledTask.create"},
                    "enable":{"operation":"platform:ScheduledTask.setEnabled"},"delete":{"handlerRef":"platform:ScheduledTask.delete"},
                    "run":{"operation":"schedules.runNow"},
                    "detail":{"data":{"record":"runRecord"},"description":"schedules.runNow"}}}
        """);
    var issues = new ArrayList<String>();
    var mapping = Map.of(new TaskKey("domain-a", "old"), "trigger-a", new TaskKey("domain-b", "old"), "trigger-b");
    TriggerUpgradeReferences.rewrite(data, "domain-b", mapping, issues, "application");
    assertEquals(parse("""
        {"panelId":"builtin-product-scheduled-tasks",
         "inputs":{"selected":{"literal":{"className":"platform:Trigger","primaryKey":"trigger-b"}},
                   "other":{"literal":"platform:Trigger~trigger-b"}},
         "title":"builtin-product-ontology-triggers", "help":"platform:ScheduledTask~old",
         "members":{"save":{"operation":"platform:Trigger.save"},"create":{"operation":"triggers.create"},
                    "enable":{"operation":"triggers.setEnabled"},"delete":{"handlerRef":"triggers.delete"},
                    "run":{"operation":"triggers.runNow"},
                    "detail":{"data":{"record":"runRecord"},"description":"schedules.runNow"}}}
        """), data);
    assertTrue(issues.isEmpty());
  }

  @Test
  void rewritesGovernedDefinitionsAndEdgesInTheCatalogPhase() {
    var db = mock(JdbcTemplate.class);
    when(db.queryForObject(anyString(), eq(Boolean.class), eq("sys_application"), anyString())).thenReturn(false);
    when(db.queryForObject(anyString(), eq(Boolean.class), eq("governed_product_object"))).thenReturn(true);
    when(db.queryForList(anyString(), eq("builtin-product-ontology-triggers"), eq("platform:ScheduledTask")))
        .thenReturn(List.of(Map.of("domain_id", "d", "kind", "OBJECT_DETAIL", "id", "Detail",
            "definition", "{\"panelId\":\"builtin-product-ontology-triggers\"}", "has_legacy_edges", true)));
    var issues = new ArrayList<String>();
    var updates = new TriggerUpgradeReferences(mock(DataSource.class)).catalog(db, Map.of(), issues);

    assertTrue(issues.isEmpty());
    verify(db, never()).update(anyString(), any(Object[].class));
    updates.run();
    verify(db).update(contains("UPDATE governed_product_object"),
        eq("{\"panelId\":\"builtin-product-scheduled-tasks\"}"), eq("d"), eq("OBJECT_DETAIL"), eq("Detail"));
    verify(db).update(contains("INSERT INTO governed_product_reference"), eq("d"), eq("OBJECT_DETAIL"), eq("Detail"),
        eq("builtin-product-ontology-triggers"), eq("platform:ScheduledTask"), eq("builtin-product-scheduled-tasks"),
        eq("platform:Trigger"));
  }

  @Test
  void reportsTypedReferenceWithoutAnInDomainMapping() {
    var data = parse("""
        {"objectType":"platform:ScheduledTask","primaryKey":"old"}
        """);
    var issues = new ArrayList<String>();
    TriggerUpgradeReferences.rewrite(data, "domain-b", Map.of(new TaskKey("domain-a", "old"), "trigger-a"), issues, "panel 43");
    assertEquals(java.util.List.of("panel 43 references missing same-domain task old"), issues);
    assertEquals("old", data.path("primaryKey").textValue());
  }
}
