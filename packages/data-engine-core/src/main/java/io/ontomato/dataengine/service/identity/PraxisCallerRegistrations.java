package io.ontomato.dataengine.service.identity;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import jakarta.annotation.PostConstruct;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Domain-owned records of who personally authorized an execution. */
@Service
public class PraxisCallerRegistrations {
  public record Coordinate(UUID runId, UUID workItemId, UUID mailboxItemId) {}

  private final JdbcTemplate jdbc;
  private final UserCredentials credentials;

  public PraxisCallerRegistrations(JdbcTemplate jdbc, UserCredentials credentials) {
    this.jdbc = jdbc;
    this.credentials = credentials;
  }

  @PostConstruct
  void initialize() {
    jdbc.execute("""
        CREATE TABLE IF NOT EXISTS praxis_caller_registration (
          domain_id text NOT NULL,
          run_id uuid,
          work_item_id uuid,
          mailbox_item_id uuid,
          user_id text NOT NULL,
          CHECK ((run_id IS NULL) <> (mailbox_item_id IS NULL)),
          CHECK (work_item_id IS NULL OR run_id IS NOT NULL),
          UNIQUE NULLS NOT DISTINCT (domain_id, run_id, work_item_id, mailbox_item_id)
        )
        """);
  }

  @Transactional
  public void register(User user, Coordinate coordinate) {
    String domain = user.getDomainId();
    int inserted = jdbc.update("""
        INSERT INTO praxis_caller_registration (domain_id, run_id, work_item_id, mailbox_item_id, user_id)
        VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
        """, domain, coordinate.runId(), coordinate.workItemId(), coordinate.mailboxItemId(), user.getId());
    if (inserted == 0 && !user.getId().equals(requireOwner(domain, coordinate))) {
      throw new AgentHttpException(403, "PRAXIS_CALLER_ALREADY_BOUND", "Execution already belongs to another caller");
    }
    credentials.prepareForExecutionSetting(user);
  }

  public String requireOwner(String domain, Coordinate coordinate) {
    List<String> registered = jdbc.queryForList("""
        SELECT user_id FROM praxis_caller_registration
        WHERE domain_id = ? AND run_id IS NOT DISTINCT FROM ?
          AND work_item_id IS NOT DISTINCT FROM ? AND mailbox_item_id IS NOT DISTINCT FROM ?
        """, String.class, domain, coordinate.runId(), coordinate.workItemId(), coordinate.mailboxItemId());
    if (registered.isEmpty()) {
      throw new AgentHttpException(403, "PRAXIS_CALLER_NOT_REGISTERED", "No member registered this execution");
    }
    return registered.getFirst();
  }

  public void removeRun(String domain, UUID runId) {
    jdbc.update("DELETE FROM praxis_caller_registration WHERE domain_id = ? AND run_id = ?", domain, runId);
  }

  public void removeMailboxItem(String domain, UUID mailboxItemId) {
    jdbc.update("DELETE FROM praxis_caller_registration WHERE domain_id = ? AND mailbox_item_id = ?",
        domain, mailboxItemId);
  }
}
