package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import java.util.Locale;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;

class DomainMembershipRefusalLocalizationTest {

    private final SysDomainMembershipDao membershipDao = mock(SysDomainMembershipDao.class);
    private final SysDomainDao domainDao = mock(SysDomainDao.class);
    private final SysUserDao userDao = mock(SysUserDao.class);
    private final DomainMembershipSvc memberships = new DomainMembershipSvc(membershipDao, domainDao, userDao);

    @AfterEach
    void resetLocale() {
        LocaleContextHolder.resetLocaleContext();
    }

    @Test
    void addRefusesBuiltInAdminFromAnotherDomainWithStableCodeAndLocalizedCopy() {
        when(userDao.getById("admin-a")).thenReturn(activeUser("admin-a"));
        when(domainDao.getById("domain-b")).thenReturn(domain("domain-b"));
        when(membershipDao.queryList(any())).thenReturn(List.of(
                SysDomainMembership.builder().userId("admin-a").domainId("domain-a").isAdmin(1).build()));

        OwnerRefusal zhRefusal = refusalIn(Locale.SIMPLIFIED_CHINESE, () -> memberships.add("admin-a", "domain-b", false));
        OwnerRefusal enRefusal = refusalIn(Locale.ENGLISH, () -> memberships.add("admin-a", "domain-b", false));

        assertEquals("MEMBER_DOMAIN_ADMIN_ELSEWHERE", zhRefusal.code());
        assertEquals("MEMBER_DOMAIN_ADMIN_ELSEWHERE", enRefusal.code());
        assertNotEquals(zhRefusal.getMessage(), enRefusal.getMessage());
        assertNotEquals("A built-in domain admin cannot join another domain!", zhRefusal.getMessage());
        assertNotEquals("A built-in domain admin cannot join another domain!", enRefusal.getMessage());
    }

    @Test
    void addAndRequireRefuseInvalidAccountMissingDomainAndMissingMemberWithStableCodes() {
        when(userDao.getById(SystemUtils.SUPER_ADMIN)).thenReturn(activeUser(SystemUtils.SUPER_ADMIN));
        when(userDao.getById("alice")).thenReturn(activeUser("alice"));
        when(domainDao.getById("missing-domain")).thenReturn(null);
        when(domainDao.getById("domain-a")).thenReturn(domain("domain-a"));
        when(membershipDao.queryList(any())).thenReturn(List.of());

        OwnerRefusal zhSuper = refusalIn(Locale.SIMPLIFIED_CHINESE,
                () -> memberships.add(SystemUtils.SUPER_ADMIN, "domain-a", false));
        OwnerRefusal enSuper = refusalIn(Locale.ENGLISH,
                () -> memberships.add(SystemUtils.SUPER_ADMIN, "domain-a", false));
        assertEquals("MEMBER_CANNOT_JOIN_DOMAIN", zhSuper.code());
        assertEquals("MEMBER_CANNOT_JOIN_DOMAIN", enSuper.code());
        assertNotEquals(zhSuper.getMessage(), enSuper.getMessage());
        assertNotEquals("User cannot be added to a business domain!", zhSuper.getMessage());
        assertNotEquals("User cannot be added to a business domain!", enSuper.getMessage());

        OwnerRefusal zhDomain = refusalIn(Locale.SIMPLIFIED_CHINESE,
                () -> memberships.add("alice", "missing-domain", false));
        OwnerRefusal enDomain = refusalIn(Locale.ENGLISH,
                () -> memberships.add("alice", "missing-domain", false));
        assertEquals("DOMAIN_NOT_FOUND", zhDomain.code());
        assertEquals("DOMAIN_NOT_FOUND", enDomain.code());
        assertNotEquals(zhDomain.getMessage(), enDomain.getMessage());
        assertNotEquals("Domain not found!", zhDomain.getMessage());
        assertNotEquals("Domain not found!", enDomain.getMessage());

        OwnerRefusal zhMissing = refusalIn(Locale.SIMPLIFIED_CHINESE,
                () -> memberships.require("alice", "domain-a"));
        OwnerRefusal enMissing = refusalIn(Locale.ENGLISH,
                () -> memberships.require("alice", "domain-a"));
        assertEquals("MEMBER_NOT_IN_DOMAIN", zhMissing.code());
        assertEquals("MEMBER_NOT_IN_DOMAIN", enMissing.code());
        assertNotEquals(zhMissing.getMessage(), enMissing.getMessage());
        assertNotEquals("User does not exist or does not belong to the current domain!", zhMissing.getMessage());
        assertNotEquals("User does not exist or does not belong to the current domain!", enMissing.getMessage());
    }

    private static OwnerRefusal refusalIn(Locale locale, Runnable call) {
        LocaleContextHolder.setLocale(locale);
        return assertThrows(OwnerRefusal.class, call::run);
    }

    private static SysUser activeUser(String id) {
        SysUser user = new SysUser();
        user.setId(id);
        user.setActive(1);
        user.setEnable(1);
        return user;
    }

    private static SysDomain domain(String id) {
        SysDomain domain = new SysDomain();
        domain.setId(id);
        domain.setName(id);
        return domain;
    }
}
