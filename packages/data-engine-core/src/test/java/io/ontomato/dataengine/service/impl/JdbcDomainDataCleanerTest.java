package io.ontomato.dataengine.service.impl;

import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.sys.impl.DomainDataTable;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class JdbcDomainDataCleanerTest {
    @Test
    void locksTheStreamBeforeLockingOrDeletingDomainRows() {
        var jdbc = mock(JdbcTemplate.class);
        var events = mock(PlatformEvents.class);
        var manager = mock(PlatformTransactionManager.class);
        var transactions = new TransactionTemplate(manager);
        var transaction = new SimpleTransactionStatus();
        when(manager.getTransaction(transactions)).thenReturn(transaction);
        when(jdbc.queryForList(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()", String.class))
                .thenReturn(List.of("sys_domain_membership"));
        var cleaner = new JdbcDomainDataCleaner(jdbc, transactions, events,
                mock(DomainDeletionCleanupRecovery.class), mock(VectorResourceDao.class));

        cleaner.deleteDomainAtomically("domain", "Domain", "actor", "actor-login");

        var calls = inOrder(manager, events, jdbc);
        calls.verify(manager).getTransaction(transactions);
        calls.verify(events).lockStream();
        calls.verify(jdbc).queryForList("SELECT id FROM sys_domain WHERE id = ? FOR UPDATE", String.class, "domain");
        calls.verify(jdbc).update(DomainDataTable.SYS_DOMAIN_MEMBERSHIP.domainDeleteSql(), "domain");
        calls.verify(jdbc).update("DELETE FROM sys_domain WHERE id = ?", "domain");
        calls.verify(events).appendDomainDeleted("domain", "Domain", "actor", "actor-login");
        calls.verify(manager).commit(transaction);
    }
}
