package io.ontomato.dataengine.test;

import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.context.SaTokenContextForThreadLocal;
import org.junit.jupiter.api.extension.AfterEachCallback;
import org.junit.jupiter.api.extension.ExtensionContext;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.web.context.request.RequestContextHolder;

/**
 * Clears thread-local Spring request attributes, locale context, and Sa-Token contexts after every test
 * so simulated HTTP requests from one test cannot pollute per-request authorization caches in subsequent tests.
 */
public final class RequestContextCleanupExtension implements AfterEachCallback {
    @Override
    public void afterEach(ExtensionContext context) {
        RequestContextHolder.resetRequestAttributes();
        LocaleContextHolder.resetLocaleContext();
        if (SaManager.getSaTokenContext() instanceof SaTokenContextForThreadLocal threadLocalContext) {
            threadLocalContext.clearContext();
        }
    }
}
