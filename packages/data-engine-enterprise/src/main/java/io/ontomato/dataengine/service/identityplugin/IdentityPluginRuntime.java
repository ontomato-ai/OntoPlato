package io.ontomato.dataengine.service.identityplugin;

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
import lombok.extern.slf4j.Slf4j;

@Slf4j
final class IdentityPluginRuntime {
    static final int MAX_CONCURRENT_CALLS = 32;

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
            throw error(503, "PLUGIN_BUSY", operation + " has no available worker");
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
        } catch (IdentityPluginException e) {
            log.error("{}", e.getReason());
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
            throw error(504, "PLUGIN_TIMEOUT", operation + " exceeded " + timeoutMs + " ms");
        } catch (InterruptedException e) {
            future.cancel(true);
            Thread.currentThread().interrupt();
            throw error(503, "PLUGIN_INTERRUPTED", operation + " was interrupted");
        } catch (ExecutionException e) {
            Throwable failure = e.getCause();
            String reason = failure.getClass().getSimpleName();
            // Missing binary class names are useful to operators and do not contain plugin settings.
            if (failure instanceof NoClassDefFoundError && failure.getMessage() != null
                    && failure.getMessage().matches("[A-Za-z0-9_$/]+")) {
                reason += ": " + failure.getMessage().replace('/', '.');
            }
            throw error(502, "PLUGIN_CALL_FAILED", operation + " failed (" + reason + ")");
        }
    }

    private IdentityPluginException error(int status, String code, String message) {
        return new IdentityPluginException(status, code, "Identity plugin [" + directory.id() + "] " + message);
    }
}
