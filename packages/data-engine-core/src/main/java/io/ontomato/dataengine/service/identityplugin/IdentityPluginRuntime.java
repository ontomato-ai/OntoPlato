package io.ontomato.dataengine.service.identityplugin;

import java.lang.reflect.InvocationTargetException;
import java.util.EnumSet;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import io.ontomato.dataengine.identity.spi.IdentityPlugin;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.Description;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.DirectoryHandler;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.Instance;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.PasswordHandler;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.RedirectHandler;
import io.ontomato.dataengine.plugins.ExternalJarLoader;
import io.ontomato.dataengine.plugins.ExternalJarLoader.PluginDirectory;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import lombok.extern.slf4j.Slf4j;

@Slf4j
final class IdentityPluginRuntime {
    static final int MAX_CONCURRENT_CALLS = 32;
    static final int MAX_FAILURE_DETAIL_LENGTH = 500;
    static final String PUBLIC_UNAVAILABLE_MESSAGE = "External authentication service is unavailable";
    private static final String TRUNCATION_SUFFIX = "...";
    private static final int MAX_CAUSE_DEPTH = 8;

    record Handlers(Instance instance, Description description, Optional<PasswordHandler> password,
            Optional<RedirectHandler> redirect, Optional<DirectoryHandler> directory) {
        Set<Capability> capabilities() {
            Set<Capability> result = EnumSet.noneOf(Capability.class);
            if (password.isPresent()) result.add(Capability.PASSWORD);
            if (redirect.isPresent()) result.add(Capability.REDIRECT);
            if (directory.isPresent()) result.add(Capability.DIRECTORY);
            return result;
        }
    }

    private final PluginDirectory directory;
    private final ThreadFactory threads;
    private final ThreadPoolExecutor executor;

    IdentityPluginRuntime(PluginDirectory directory) {
        this.directory = directory;
        threads = task -> {
            Thread thread = Thread.ofPlatform().daemon().name("identity-plugin-" + directory.id()).unstarted(task);
            thread.setContextClassLoader(directory.loader());
            return thread;
        };
        executor = new ThreadPoolExecutor(0, MAX_CONCURRENT_CALLS, 60, TimeUnit.SECONDS,
                new SynchronousQueue<>(), threads);
    }

    Handlers initialize(IdentityPluginConfig config) {
        if (directory.providerClasses().size() != 1) {
            throw error(422, "PLUGIN_MISCONFIGURED", "declare one SPI provider per plugin directory");
        }
        return call("create", config.timeouts().createMs(), () -> {
            IdentityPlugin plugin = directory.instantiate(directory.providerClasses().getFirst(), IdentityPlugin.class);
            Description description = plugin.describe();
            IdentityPluginViews.validate(description);
            Instance instance = plugin.create(config.settings());
            return new Handlers(instance, description, instance.password(), instance.redirect(), instance.directory());
        });
    }

    <T> T call(String operation, int timeoutMs, Callable<T> action) {
        Future<T> future;
        try {
            future = executor.submit(action);
        } catch (RejectedExecutionException e) {
            IdentityPluginException failure = error(503, "PLUGIN_BUSY", operation + " has no available worker");
            log.warn("{}", failure.operatorReason());
            throw failure;
        }
        return await(operation, timeoutMs, future);
    }

    void close(Handlers handlers, int timeoutMs) {
        executor.shutdownNow();
        try {
            var close = new java.util.concurrent.FutureTask<Void>(() -> {
                handlers.instance().close();
                return null;
            });
            threads.newThread(close).start();
            await("close", timeoutMs, close);
        } catch (IdentityPluginException ignored) {
            // Failure details were already logged by await().
        } finally {
            ExternalJarLoader.close(directory.loader());
        }
    }

    void discard() {
        executor.shutdownNow();
        ExternalJarLoader.close(directory.loader());
    }

    private <T> T await(String operation, int timeoutMs, Future<T> future) {
        try {
            return future.get(timeoutMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            future.cancel(true);
            IdentityPluginException failure = error(504, "PLUGIN_TIMEOUT", operation + " exceeded " + timeoutMs + " ms");
            log.error("{}", failure.operatorReason());
            throw failure;
        } catch (InterruptedException e) {
            future.cancel(true);
            Thread.currentThread().interrupt();
            IdentityPluginException failure = error(503, "PLUGIN_INTERRUPTED", operation + " was interrupted");
            log.warn("{}", failure.operatorReason());
            throw failure;
        } catch (ExecutionException e) {
            Throwable failure = e.getCause() != null ? e.getCause() : e;
            if (failure instanceof InvocationTargetException wrapped && wrapped.getCause() != null) {
                failure = wrapped.getCause();
            }
            String exceptionType = failureTypeName(failure);
            String detail = formatFailureDetail(failure);
            String summary = detail.isEmpty()
                    ? operation + " failed (" + exceptionType + ")"
                    : operation + " failed (" + exceptionType + "): " + detail;
            IdentityPluginException wrapped = error(502, "PLUGIN_CALL_FAILED", summary);
            log.error("{}", wrapped.operatorReason());
            throw wrapped;
        }
    }

    private IdentityPluginException error(int status, String code, String operatorSummary) {
        String operatorReason = "Identity plugin [" + directory.id() + "] " + operatorSummary;
        String publicMessage = GovernanceRefusals.currentCopy().get("auth.error.externalServiceUnavailable");
        return new IdentityPluginException(status, code, publicMessage, operatorReason);
    }

    private static String failureTypeName(Throwable failure) {
        String simple = failure.getClass().getSimpleName();
        return simple.isEmpty() ? failure.getClass().getName() : simple;
    }

    /**
     * Extracts and bounds the plugin-provided failure message without guessing or redacting secrets.
     * Plugins are responsible for keeping credentials out of exception messages.
     */
    static String formatFailureDetail(Throwable failure) {
        if (failure == null) {
            return "";
        }
        if (failure instanceof NoClassDefFoundError && failure.getMessage() != null
                && failure.getMessage().matches("[A-Za-z0-9_$/]+")) {
            return sanitizeDetail(failure.getMessage().replace('/', '.'));
        }
        Throwable cursor = failure;
        for (int depth = 0; cursor != null && depth < MAX_CAUSE_DEPTH; depth++) {
            String sanitized = sanitizeDetail(cursor.getMessage());
            if (!sanitized.isEmpty()) {
                return sanitized;
            }
            Throwable next = cursor.getCause();
            if (next == cursor) {
                break;
            }
            cursor = next;
        }
        return "";
    }

    static String sanitizeDetail(String raw) {
        if (raw == null || raw.isEmpty()) {
            return "";
        }
        StringBuilder normalized = new StringBuilder(Math.min(raw.length(), MAX_FAILURE_DETAIL_LENGTH + 16));
        boolean pendingSpace = false;
        int codePoints = 0;
        int maxBeforeSuffix = MAX_FAILURE_DETAIL_LENGTH - TRUNCATION_SUFFIX.length();
        int cutoffLength = -1;

        int i = 0;
        while (i < raw.length()) {
            int cp = raw.codePointAt(i);
            i += Character.charCount(cp);
            if (Character.isWhitespace(cp) || Character.isISOControl(cp)) {
                if (normalized.length() > 0) {
                    pendingSpace = true;
                }
                continue;
            }
            if (pendingSpace) {
                if (codePoints == maxBeforeSuffix && cutoffLength < 0) {
                    cutoffLength = normalized.length();
                }
                if (codePoints >= MAX_FAILURE_DETAIL_LENGTH) {
                    return truncateAt(normalized, cutoffLength);
                }
                normalized.append(' ');
                codePoints++;
                pendingSpace = false;
            }
            if (codePoints == maxBeforeSuffix && cutoffLength < 0) {
                cutoffLength = normalized.length();
            }
            if (codePoints >= MAX_FAILURE_DETAIL_LENGTH) {
                return truncateAt(normalized, cutoffLength);
            }
            normalized.appendCodePoint(cp);
            codePoints++;
        }
        return normalized.toString();
    }

    private static String truncateAt(StringBuilder normalized, int cutoffLength) {
        int end = cutoffLength >= 0 ? cutoffLength : normalized.length();
        while (end > 0 && normalized.charAt(end - 1) == ' ') {
            end--;
        }
        return normalized.substring(0, end) + TRUNCATION_SUFFIX;
    }
}
