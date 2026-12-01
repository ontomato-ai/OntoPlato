package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import java.util.List;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.context.ApplicationContext;
import org.springframework.mock.env.MockEnvironment;

import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.core.utils.AuthCryptoTestSupport;
import io.ontomato.dataengine.core.utils.EnterpriseAuthCrypto;
import io.ontomato.dataengine.dao.sys.*;

class SuperAdminSeedTest {

    @AfterEach
    void tearDown() {
        EnterpriseAuthCrypto.clearActive();
    }

    @Test
    void emptyDatabaseRequiresConfiguredInitialPasswordAndHashesWithActiveSalt() {
        EnterpriseAuthCrypto crypto = AuthCryptoTestSupport.installEphemeral();
        SysRoleDao roleDao = mock(SysRoleDao.class);
        SysUserDao userDao = mock(SysUserDao.class);
        SysRoleUserRltDao roleUserDao = mock(SysRoleUserRltDao.class);
        when(roleUserDao.queryList(any())).thenReturn(List.of());
        ApplicationContext ctx = mockContext(roleDao, userDao, roleUserDao);

        JdbcProps props = new JdbcProps();
        props.setInitAdmin(true);

        SuperAdminSeedImpl missingPasswordSeed = new SuperAdminSeedImpl(props, ctx, crypto, new MockEnvironment());
        IllegalStateException err = assertThrows(IllegalStateException.class, missingPasswordSeed::initSuperAdmin);
        assertTrue(err.getMessage().contains("ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD"));
        verify(userDao, never()).insert(any());

        MockEnvironment env = new MockEnvironment()
                .withProperty("ontomato.auth.initial-super-admin-password", "Generated-Strong-Init-Pass!");
        SuperAdminSeedImpl seed = new SuperAdminSeedImpl(props, ctx, crypto, env);
        seed.initSuperAdmin();

        ArgumentCaptor<SysUser> inserted = ArgumentCaptor.forClass(SysUser.class);
        verify(userDao).insert(inserted.capture());
        assertEquals("superAdmin", inserted.getValue().getLoginCode());
        assertEquals(crypto.hashPassword("Generated-Strong-Init-Pass!"), inserted.getValue().getLoginPasswd());
    }

    @Test
    void existingSuperAdminSkipsInitializationWithoutRequiringInitialPasswordEnv() {
        EnterpriseAuthCrypto crypto = AuthCryptoTestSupport.installEphemeral();
        SysRoleDao roleDao = mock(SysRoleDao.class);
        SysUserDao userDao = mock(SysUserDao.class);
        SysRoleUserRltDao roleUserDao = mock(SysRoleUserRltDao.class);
        SysRole existingRole = new SysRole();
        existingRole.setId("superAdmin");
        SysUser existingUser = new SysUser();
        existingUser.setId("superAdmin");
        existingUser.setLoginPasswd("existing-salted-hash");
        when(roleDao.getById("superAdmin")).thenReturn(existingRole);
        when(userDao.getById("superAdmin")).thenReturn(existingUser);
        when(roleUserDao.queryList(any())).thenReturn(List.of(new SysRoleUserRlt()));
        ApplicationContext ctx = mockContext(roleDao, userDao, roleUserDao);

        JdbcProps props = new JdbcProps();
        props.setInitAdmin(true);

        SuperAdminSeedImpl seed = new SuperAdminSeedImpl(props, ctx, crypto, new MockEnvironment());
        assertDoesNotThrow(seed::initSuperAdmin);
        verify(userDao, never()).insert(any());
        verify(userDao, never()).update(any(), any());
    }

    private static ApplicationContext mockContext(SysRoleDao roleDao, SysUserDao userDao, SysRoleUserRltDao roleUserDao) {
        ApplicationContext ctx = mock(ApplicationContext.class);
        when(ctx.getBean(SysRoleDao.class)).thenReturn(roleDao);
        when(ctx.getBean(SysUserDao.class)).thenReturn(userDao);
        when(ctx.getBean(SysRoleUserRltDao.class)).thenReturn(roleUserDao);
        return ctx;
    }
}
