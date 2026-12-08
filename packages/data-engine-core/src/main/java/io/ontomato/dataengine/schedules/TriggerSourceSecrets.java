package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.dataAdapter.SecretCipher;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * Keeps ingress credentials out of trigger definitions and run snapshots while preserving the product's one-trigger
 * authoring model. The definition stores only non-secret fields; encrypted values live in trigger_source_secret.
 */
@Component
class TriggerSourceSecrets {
  static final String MASK = "********";
  private static final Set<String> SECRET_FIELDS = Set.of("password", "uri");
  private final JdbcTemplate db;
  private final SecretCipher cipher;

  TriggerSourceSecrets(JdbcTemplate db, SecretCipher cipher) {
    this.db = db;
    this.cipher = cipher;
  }

  record Prepared(TaskDefinition definition, ObjectNode sealed) {
    boolean hasSecrets() { return !sealed.isEmpty(); }
  }

  Prepared prepare(String taskId, TaskDefinition definition) {
    if (!definition.eventDriven()) return new Prepared(definition, object());
    var content = (ObjectNode) definition.content().deepCopy();
    var source = (ObjectNode) content.path("source").deepCopy();
    var ingress = (ObjectNode) source.path("ingress").deepCopy();
    var existing = sealed(taskId);
    var sealed = object();
    for (String field : SECRET_FIELDS) {
      JsonNode incoming = ingress.get(field);
      String prior = existing.path(field).asText("");
      String value = null;
      if (incoming == null || (incoming.isTextual() && MASK.equals(incoming.asText()))) {
        value = prior.isBlank() ? null : prior;
      } else if (incoming.isTextual()) {
        value = incoming.asText();
      } else if (!incoming.isNull()) {
        throw bad("Ingress secret " + field + " must be text");
      }
      ingress.remove(field);
      if (value != null && !value.isEmpty()) sealed.put(field, cipher.encrypt(value));
    }
    source.set("ingress", ingress);
    content.set("source", source);
    return new Prepared(new TaskDefinition(definition.title(), definition.appId(), content,
        definition.formRevision(), definition.frequency(), definition.timeZone(), definition.notifyEmail(),
        definition.description(), definition.targetKind(), definition.targetId()), sealed);
  }

  void save(String taskId, ObjectNode sealed) {
    if (sealed.isEmpty()) {
      db.update("DELETE FROM trigger_source_secret WHERE task_id=?", taskId);
      return;
    }
    db.update("""
        INSERT INTO trigger_source_secret(task_id,sealed_fields) VALUES(?,?::jsonb)
        ON CONFLICT(task_id) DO UPDATE SET sealed_fields=EXCLUDED.sealed_fields,updated_at=now()
        """, taskId, sealed.toString());
  }

  ObjectNode sealed(String taskId) {
    var rows = db.query("SELECT sealed_fields FROM trigger_source_secret WHERE task_id=?",
        (row, index) -> parse(row.getString(1)), taskId);
    return rows.isEmpty() || !rows.getFirst().isObject() ? object() : (ObjectNode) rows.getFirst();
  }

  ObjectNode ingressWithSecrets(Trigger trigger) {
    var ingress = (ObjectNode) trigger.definition().source().ingress().deepCopy();
    var sealed = sealed(trigger.id());
    for (String field : SECRET_FIELDS) {
      var encrypted = sealed.get(field);
      if (encrypted != null && encrypted.isTextual() && !encrypted.asText().isBlank())
        ingress.put(field, cipher.decrypt(encrypted.asText()));
    }
    return ingress;
  }

  boolean configured(String taskId) {
    var sealed = sealed(taskId);
    return !sealed.isEmpty();
  }
}
