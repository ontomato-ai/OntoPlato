package io.ontomato.dataengine.test;

import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.dao.sys.CSysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScopeDao;

class InMemoryDaoTest {

    @Test
    void immutableCollectionConditionsIgnoreNullFieldsWithoutThrowing() {
        SysOrgGrantScope preset = SysOrgGrantScope.preset("A", "root");
        preset.setId("preset-1");
        SysOrgGrantScope targeted = SysOrgGrantScope.builder()
                .id("scope-1")
                .domainId("A")
                .grantType("organization")
                .sourceId("locked")
                .scopeType("organization")
                .targetId("old-dept")
                .build();
        SysOrgGrantScope nullId = SysOrgGrantScope.preset("A", "root");

        InMemoryDao<SysOrgGrantScope> store = new InMemoryDao<>(List.of(preset, targeted, nullId));
        SysOrgGrantScopeDao dao = store.proxy(SysOrgGrantScopeDao.class);

        Set<String> immutableTargets = Set.copyOf(List.of("old-dept"));
        CSysOrgGrantScope targetOnly = CSysOrgGrantScope.builder().targetIds(immutableTargets).build();
        assertEquals(List.of(targeted), dao.queryList(targetOnly));

        dao.deleteByCdt(targetOnly);
        assertEquals(2, store.records().size());
        assertTrue(store.records().contains(preset));
        assertTrue(store.records().contains(nullId));

        Set<String> immutableIds = Set.copyOf(List.of("preset-1"));
        assertEquals(List.of(preset), dao.getByIds(immutableIds));

        dao.deleteByIds(immutableIds);
        assertEquals(List.of(nullId), store.records());
    }
}
