package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.List;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.dao.sys.CSysDomain;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;

/**
 * listDomainIds reads every domain without a caller-permission check,
 * so domain lifecycle migrations can enumerate domains with no current user.
 */
class DomainSvcListIdsTest {

    @Test
    void listDomainIdsReturnsDaoIdsWithoutLogin() {
        SysDomainDao domainDao = mock(SysDomainDao.class);
        when(domainDao.queryList(any(CSysDomain.class)))
                .thenReturn(List.of(new SysDomain("A", "A", ""), new SysDomain("B", "B", "")));
        var entryPolicies = mock(ApplicationEntryPolicies.class);
        DomainSvcImpl svc = new DomainSvcImpl(domainDao, null, null, null, null, null, null, null, null,
                null, null, null, entryPolicies, null);
        assertEquals(List.of("A", "B"), svc.listDomainIds());
        verifyNoInteractions(entryPolicies);
    }
}
