package io.ontomato.dataengine.service.sys.impl;

import java.util.List;

import org.springframework.context.ApplicationContext;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.core.db.jdbc.SuperAdminSeed;
import io.ontomato.dataengine.core.utils.EnterpriseAuthCrypto;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.CSysUser;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component
@RequiredArgsConstructor
public class SuperAdminSeedImpl implements SuperAdminSeed {

    final JdbcProps props;

    final ApplicationContext applicationContext;

    final EnterpriseAuthCrypto authCrypto;

    final Environment environment;

    @Override
    public void initSuperAdmin() {
        if (!props.isInitAdmin()) {
            return;
        }

        final String sid = "superAdmin";

        // 1. sys_role
        SysRoleDao roleDao = applicationContext.getBean(SysRoleDao.class);
        SysRole superAdminRole = roleDao.getById(sid);
        if (superAdminRole == null) {
            CSysRole cdt = new CSysRole();
            cdt.setRoleName("superAdmin");
            roleDao.deleteByCdt(cdt);

            superAdminRole = new SysRole();
            superAdminRole.setId(sid);
            superAdminRole.setRoleName("superAdmin");
            superAdminRole.setRoleType(1);
            superAdminRole.setRoleDesc("超级管理员，可创建域和管理所有域");
            roleDao.insert(superAdminRole);
        }

        // 2. sys_user
        SysUserDao userDao = applicationContext.getBean(SysUserDao.class);
        SysUser superAdminUser = userDao.getById(sid);
        if (superAdminUser == null) {
            String initialPassword = environment.getProperty("ontomato.auth.initial-super-admin-password");
            if (initialPassword == null || initialPassword.isBlank()) {
                throw new IllegalStateException(
                        "Missing required ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD (ontomato.auth.initial-super-admin-password) to initialize superAdmin");
            }
            CSysUser cdt = new CSysUser();
            cdt.setLoginCodeEqual("superAdmin");
            userDao.deleteByCdt(cdt);

            superAdminUser = new SysUser();
            superAdminUser.setId(sid);
            superAdminUser.setLoginCode("superAdmin");
            superAdminUser.setUserName("superAdmin");
            superAdminUser.setLoginPasswd(authCrypto.hashPassword(initialPassword));
            superAdminUser.setActive(1);
            superAdminUser.setEnable(1);
            superAdminUser.setNotes("超级管理员");
            userDao.insert(superAdminUser);

            log.info("Initialized superAdmin account from configured initial password");
        }

        // 3. sys_role_user_rlt
        SysRoleUserRltDao roleUserDao = applicationContext.getBean(SysRoleUserRltDao.class);
        CSysRoleUserRlt rltCdt = new CSysRoleUserRlt();
        rltCdt.setUserIdEqual(sid);
        rltCdt.setRoleIdEqual(sid);
        List<SysRoleUserRlt> existing = roleUserDao.queryList(rltCdt);
        if (existing.isEmpty()) {
            SysRoleUserRlt rlt = new SysRoleUserRlt();
            rlt.setId(sid);
            rlt.setUserId(sid);
            rlt.setRoleId(sid);
            roleUserDao.insert(rlt);
        }
    }
}
