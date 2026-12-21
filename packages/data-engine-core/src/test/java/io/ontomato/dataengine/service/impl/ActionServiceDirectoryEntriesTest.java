package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;

class ActionServiceDirectoryEntriesTest {
    @Test
    void scopedDirectoryEntriesUseTheSameDefinitionAdmissionWithoutHydratingFunctions() {
        var dao = mock(ActionDao.class);
        var functions = mock(FunctionDao.class);
        var authorization = mock(ActionAuthorization.class);
        var service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
        ReflectionTestUtils.setField(service, "actionDao", dao);
        ReflectionTestUtils.setField(service, "functionDao", functions);
        ReflectionTestUtils.setField(service, "authorization", authorization);
        var subject = new SubjectContext(new VerifiedIdentity("domain", "member", CredentialLimit.UNRESTRICTED),
                null, Map.of(), Set.of(), Set.of());
        var visible = action("visible");
        var hidden = action("hidden");
        var ids = Set.of("visible", "hidden");
        when(dao.definitionDirectoryEntries("domain", ids)).thenReturn(List.of(visible, hidden));
        when(authorization.allowsDefinition(subject, visible)).thenReturn(true);
        when(authorization.allowsDefinition(subject, hidden)).thenReturn(false);

        assertEquals(List.of(visible), service.listVisibleDirectoryEntries(subject, ids));
        assertEquals(List.of(), service.listVisibleDirectoryEntries(subject, Set.of()));

        verify(dao).definitionDirectoryEntries("domain", ids);
        verify(authorization).allowsDefinition(subject, visible);
        verify(authorization).allowsDefinition(subject, hidden);
        verify(dao, never()).queryList(null, null, null, "domain");
        verifyNoInteractions(functions);
    }

    private static Action action(String id) {
        var action = new Action();
        action.setId(id);
        action.setName(id);
        action.setStatus(Action.STATUS_PUBLISHED);
        action.setDomainId("domain");
        return action;
    }
}
