package io.ontomato.dataengine.service.sys.impl;

import java.util.List;
import java.util.HashMap;
import java.util.Map;

import org.springframework.beans.factory.InitializingBean;

import io.ontomato.dataengine.dao.sys.SysSaTokenKV;
import io.ontomato.dataengine.dao.sys.SysSaTokenKVDao;

import cn.dev33.satoken.dao.SaTokenDao;
import cn.dev33.satoken.dao.SaTokenDaoDefaultImpl;
import cn.dev33.satoken.dao.auto.SaTokenDaoByObjectFollowString;
import cn.dev33.satoken.context.SaHolder;
import cn.dev33.satoken.session.SaSession;
import cn.dev33.satoken.stp.StpUtil;
import jakarta.servlet.http.HttpServletRequest;
import lombok.extern.slf4j.Slf4j;

/**
 * PostgreSQL is authoritative in a cluster. Single-instance mode retains the local cache.
 */
@Slf4j
public class SaTokenDaoImpl implements SaTokenDaoByObjectFollowString, InitializingBean {

    final SysSaTokenKVDao kvDao;

    final SaTokenDaoDefaultImpl inner = new SaTokenDaoDefaultImpl();
    private final boolean shared;
    private static final String REQUEST_ROWS = SaTokenDaoImpl.class.getName() + ".rows";
    private static final class RequestRows {
        final String token;
        final String sessionKey;
        final Map<String, SysSaTokenKV> values;
        SaSession decodedSession;

        RequestRows(String token, String sessionKey, Map<String, SysSaTokenKV> values) {
            this.token = token;
            this.sessionKey = sessionKey;
            this.values = values;
        }
    }

    public SaTokenDaoImpl(SysSaTokenKVDao kvDao) {
        this(kvDao, false);
    }

    public SaTokenDaoImpl(SysSaTokenKVDao kvDao, boolean shared) {
        this.kvDao = kvDao;
        this.shared = shared;
    }

    @Override
    public void afterPropertiesSet() throws Exception {
        if (shared) return;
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
        if (!shared) return inner.get(key);
        SysSaTokenKV entry = sharedRow(key);
        return remaining(entry) == SaTokenDao.NOT_VALUE_EXPIRE ? null : entry.getVal();
    }

    @Override
    public SaSession getSession(String key) {
        if (!shared) return SaTokenDaoByObjectFollowString.super.getSession(key);
        SysSaTokenKV row = sharedRow(key);
        if (remaining(row) == SaTokenDao.NOT_VALUE_EXPIRE) return null;
        var request = currentRequest();
        if (request != null && request.getAttribute(REQUEST_ROWS) instanceof RequestRows loaded
                && key.equals(loaded.sessionKey) && row == loaded.values.get(key)) {
            // The corresponding row has already been checked. Mutations clear this per-request view.
            if (loaded.decodedSession == null) {
                loaded.decodedSession = cn.dev33.satoken.SaManager.getSaSerializerTemplate()
                        .stringToObject(row.getVal(), SaSession.class);
            }
            return loaded.decodedSession;
        }
        return cn.dev33.satoken.SaManager.getSaSerializerTemplate().stringToObject(row.getVal(), SaSession.class);
    }

    @Override
    public long getTimeout(String key) {
        return shared ? remaining(sharedRow(key)) : inner.getTimeout(key);
    }

    @Override
    public List<String> searchData(String prefix, String keyword, int start, int size, boolean sortType) {
        if (!shared) return inner.searchData(prefix, keyword, start, size, sortType);
        return kvDao.searchUnexpiredKeys(prefix == null ? "" : prefix, keyword == null ? "" : keyword,
                start, size, sortType, System.currentTimeMillis());
    }

    @Override
    public void delete(String key) {
        discardRequestRows();
        kvDao.deleteById(key);
        if (!shared) inner.delete(key);
    }

    @Override
    public void set(String key, String value, long timeout) {
        if (timeout == 0 || timeout <= SaTokenDao.NOT_VALUE_EXPIRE) { return; }
        discardRequestRows();
        kvDao.upsert(new SysSaTokenKV(key, value, toExpire(timeout)));
        if (!shared) inner.set(key, value, timeout);
    }

    @Override
    public void update(String key, String value) {
        discardRequestRows();
        kvDao.updateSelective(key, new SysSaTokenKV(null, value, null));
        if (!shared) inner.update(key, value);
    }

    @Override
    public void updateTimeout(String key, long timeout) {
        discardRequestRows();
        kvDao.updateSelective(key, new SysSaTokenKV(null, null, toExpire(timeout)));
        if (!shared) inner.updateTimeout(key, timeout);
    }

    private SysSaTokenKV sharedRow(String key) {
        var request = currentRequest();
        if (request == null) return kvDao.getById(key);
        String token = StpUtil.getTokenValue();
        if (token == null || token.isEmpty()) return kvDao.getById(key);
        if (request.getAttribute(REQUEST_ROWS) instanceof RequestRows loaded && token.equals(loaded.token)) {
            return loaded.values.containsKey(key) ? loaded.values.get(key) : kvDao.getById(key);
        }
        var logic = StpUtil.stpLogic;
        String mappingKey = logic.splicingKeyTokenValue(token);
        String sessionKey = logic.splicingKeyTokenSession(token);
        String activityKey = logic.splicingKeyLastActiveTime(token);
        if (!key.equals(mappingKey) && !key.equals(sessionKey) && !key.equals(activityKey)) return kvDao.getById(key);

        // Read the presented token's records together. The snapshot is discarded after this request.
        var rows = new HashMap<String, SysSaTokenKV>();
        rows.put(mappingKey, null);
        rows.put(sessionKey, null);
        rows.put(activityKey, null);
        kvDao.findTokenState(mappingKey, sessionKey, activityKey).forEach(row -> rows.put(row.getId(), row));
        request.setAttribute(REQUEST_ROWS, new RequestRows(token, sessionKey, rows));
        return rows.get(key);
    }

    private HttpServletRequest currentRequest() {
        if (SaHolder.getContext().isValid() && SaHolder.getRequest().getSource() instanceof HttpServletRequest request) {
            return request;
        }
        return null;
    }

    private void discardRequestRows() {
        if (!shared) return;
        var request = currentRequest();
        if (request != null) request.removeAttribute(REQUEST_ROWS);
    }

    private static long remaining(SysSaTokenKV entry) {
        if (entry == null || entry.getTimeout() == null) return SaTokenDao.NOT_VALUE_EXPIRE;
        long expiry = entry.getTimeout();
        if (expiry == SaTokenDao.NEVER_EXPIRE) return expiry;
        long millis = expiry - System.currentTimeMillis();
        return millis <= 0 ? SaTokenDao.NOT_VALUE_EXPIRE : millis / 1000;
    }

    private long toExpire(long timeout) {
        return timeout == SaTokenDao.NEVER_EXPIRE ? SaTokenDao.NEVER_EXPIRE : System.currentTimeMillis() + timeout * 1000;
    }

}
