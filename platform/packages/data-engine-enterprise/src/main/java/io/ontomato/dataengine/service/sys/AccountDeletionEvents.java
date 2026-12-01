package io.ontomato.dataengine.service.sys;

import io.ontomato.dataengine.applications.ApplicationEntryEvents;
import java.util.Collection;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronizationManager;

@Service
public class AccountDeletionEvents {
    private final JdbcTemplate jdbc;

    public AccountDeletionEvents(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    public void lockDeletionStream() {
        if (!TransactionSynchronizationManager.isActualTransactionActive())
            throw new IllegalStateException("Deletion events require the account deletion transaction");
        // Take the lock before allocating sequence numbers; hold until commit, not merely until insertion.
        ApplicationEntryEvents.lockStream(jdbc);
    }

    public void append(Collection<String> userIds) {
        for (String id : userIds.stream().sorted().toList())
            jdbc.update("INSERT INTO sys_account_deletion_event(user_id) VALUES (?)", id);
    }

}
