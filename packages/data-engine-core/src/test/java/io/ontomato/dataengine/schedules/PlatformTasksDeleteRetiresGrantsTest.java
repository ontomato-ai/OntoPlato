package io.ontomato.dataengine.schedules;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.contains;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class PlatformTasksDeleteRetiresGrantsTest {
    @Test
    void deleteRetiresTriggerObjectGrantsInSameTransaction() {
        var store = mock(TaskStore.class);
        var jdbc = mock(JdbcTemplate.class);
        when(store.jdbc()).thenReturn(jdbc);
        var identities = mock(SaTokenIdentityService.class);
        var definitions = mock(CapabilityDefinitions.class);
        var policies = mock(AuthorizationPolicies.class);
        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());

        var tasks = new PlatformTasks(
                store, identities, mock(ScheduleIdentity.class), mock(UserCredentials.class),
                mock(ScheduleApplications.class), mock(TriggerCapabilities.class),
                definitions, new TransactionTemplate(txManager), mock(DomainCoauthorValidator.class));
        ReflectionTestUtils.setField(tasks, "authorizationPolicies", policies);

        var user = new UserDetail();
        user.setId("u1");
        user.setDomainId("d1");
        user.setEnable(true);
        when(identities.getCurrentUser()).thenReturn(user);
        var subject = new SubjectContext(
                new VerifiedIdentity("d1", "u1", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true),
                Map.of(), Set.of(), Set.of());
        when(definitions.subject(user)).thenReturn(subject);
        when(definitions.canRead(any(), any())).thenReturn(true);

        var trigger = mock(Trigger.class);
        when(trigger.id()).thenReturn("trig-1");
        when(trigger.domain()).thenReturn("d1");
        when(trigger.creator()).thenReturn("u1");
        when(trigger.status()).thenReturn(Trigger.PUBLISHED);
        when(trigger.coauthors()).thenReturn(List.of());
        when(trigger.revision()).thenReturn(2L);
        when(store.get("trig-1", true)).thenReturn(trigger);
        when(jdbc.queryForObject(contains("trigger_run"), eq(Integer.class), eq("trig-1"))).thenReturn(0);

        tasks.delete("trig-1", "\"2\"");

        verify(jdbc).update("DELETE FROM trigger_def WHERE id=?", "trig-1");
        verify(policies).retireObject(new ObjectTarget("d1", Kind.TRIGGER, "trig-1"));
    }

    @Test
    void deleteUserRetiresTriggerGrantsBeforeDeletingTriggerDefs() {
        var jdbc = mock(JdbcTemplate.class);
        var store = new TaskStore(jdbc, null);
        when(jdbc.queryForObject("SELECT to_regclass('object_policy_grant') IS NOT NULL", Boolean.class))
                .thenReturn(true);

        store.deleteUser("u1");

        verify(jdbc).update(contains("DELETE FROM object_policy_grant"), eq("u1"));
        verify(jdbc).update("DELETE FROM trigger_def WHERE creator_id=?", "u1");
        verify(jdbc).update("DELETE FROM platform_task_credential WHERE creator_id=?", "u1");
    }
}
