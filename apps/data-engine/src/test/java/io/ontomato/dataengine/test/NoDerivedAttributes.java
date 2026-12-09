package io.ontomato.dataengine.test;

import java.util.List;

import org.springframework.transaction.support.TransactionTemplate;

import io.ontomato.dataengine.dao.sys.SysPermissionAttrSource;
import io.ontomato.dataengine.dao.sys.SysPermissionAttrSourceDao;
import io.ontomato.dataengine.service.sys.impl.PermissionAttributeSources;

/** Derived user attribute sources of a domain that defines none: they never read a source class. */
public final class NoDerivedAttributes {

    private NoDerivedAttributes() {
    }

    public static PermissionAttributeSources sources() {
        return new PermissionAttributeSources(
                new InMemoryDao<SysPermissionAttrSource>(List.of()).proxy(SysPermissionAttrSourceDao.class),
                null, null, null, new TransactionTemplate(new PseudoTransactionManager()), null);
    }
}
