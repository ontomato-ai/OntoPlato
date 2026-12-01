package io.ontomato.dataengine.service.sys.impl;

import java.util.List;

import org.springframework.beans.factory.InitializingBean;

import io.ontomato.dataengine.dao.sys.SysSaTokenKV;
import io.ontomato.dataengine.dao.sys.SysSaTokenKVDao;

import cn.dev33.satoken.dao.SaTokenDao;
import cn.dev33.satoken.dao.SaTokenDaoDefaultImpl;
import cn.dev33.satoken.dao.auto.SaTokenDaoByObjectFollowString;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * In-memory acceleration + synchronous persistence: memory is updated only after the DB write succeeds, and a DB write failure is thrown straight back to the caller.
 */
@Slf4j
@RequiredArgsConstructor
public class SaTokenDaoImpl implements SaTokenDaoByObjectFollowString, InitializingBean {

    final SysSaTokenKVDao kvDao;

    final SaTokenDaoDefaultImpl inner = new SaTokenDaoDefaultImpl();

    @Override
    public void afterPropertiesSet() throws Exception {
        long now = System.currentTimeMillis();
        int loadedCount = 0;

        List<SysSaTokenKV> list = kvDao.findUnexpired(now);

        for (SysSaTokenKV kv : list) {
            // Compute the remaining time to live (seconds)
            long timeout;
            if (kv.getTimeout() == SaTokenDao.NEVER_EXPIRE) {
                timeout = SaTokenDao.NEVER_EXPIRE;
            } else {
                timeout = (kv.getTimeout() - System.currentTimeMillis()) / 1000;
                if (timeout <= 0)
                    continue; // Already expired
            }

            // Load into memory
            inner.set(kv.getId(), kv.getVal(), timeout);
            loadedCount++;
        }

        log.info("Sa-Token data loaded, {} valid records in total", loadedCount);
    }

    @Override
    public String get(String key) {
        return inner.get(key);
    }

    @Override
    public long getTimeout(String key) {
        return inner.getTimeout(key);
    }

    @Override
    public List<String> searchData(String prefix, String keyword, int start, int size, boolean sortType) {
        return inner.searchData(prefix, keyword, start, size, sortType);
    }

    @Override
    public void delete(String key) {
        kvDao.deleteById(key);
        inner.delete(key);
    }

    @Override
    public void set(String key, String value, long timeout) {
        if (timeout == 0 || timeout <= SaTokenDao.NOT_VALUE_EXPIRE) { return; }
        kvDao.upsert(new SysSaTokenKV(key, value, toExpire(timeout)));
        inner.set(key, value, timeout);
    }

    @Override
    public void update(String key, String value) {
        kvDao.updateSelective(key, new SysSaTokenKV(null, value, null));
        inner.update(key, value);
    }

    @Override
    public void updateTimeout(String key, long timeout) {
        kvDao.updateSelective(key, new SysSaTokenKV(null, null, toExpire(timeout)));
        inner.updateTimeout(key, timeout);
    }

    private long toExpire(long timeout) {
        return timeout == SaTokenDao.NEVER_EXPIRE ? SaTokenDao.NEVER_EXPIRE : System.currentTimeMillis() + timeout * 1000;
    }

}
