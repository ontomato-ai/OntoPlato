package io.ontomato.dataengine.service.identityplugin;

import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.DIRECTORY;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.PASSWORD;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.REDIRECT;
import static org.junit.jupiter.api.Assertions.*;

import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

import org.apache.logging.log4j.Level;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.core.LogEvent;
import org.apache.logging.log4j.core.Logger;
import org.apache.logging.log4j.core.appender.AbstractAppender;
import org.apache.logging.log4j.core.config.Property;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.env.MockEnvironment;

import io.ontomato.dataengine.identity.spi.IdentityPluginApi;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.LoadStatus;

class IdentityPluginRegistryTest {
    @TempDir Path root;

    @Test
    void mountConfigurationResolvesLiteralSecretsAndRejectsDuplicatePasswordProviders() {
        var env = new MockEnvironment().withProperty("PLUGIN_BIND", "example\"value\\with#characters");
        var configs = IdentityPluginRegistry.parseDocument("""
                plugins:
                  - id: lookup-ldap
                    allowedCapabilities: [password]
                    settings:
                      bindPassword: "${PLUGIN_BIND}"
                    timeoutsMs:
                      password: 30
                  - id: other-ldap
                    allowedCapabilities: [password]
                """, env);
        var first = configs.getFirst();
        assertEquals(env.getProperty("PLUGIN_BIND"), first.settings().get("bindPassword"));
        assertEquals(30, first.timeouts().passwordMs());
        assertThrows(IllegalStateException.class, () -> new IdentityPluginRegistry(configs, root, ""));
    }

    @Test
    void rejectsUnlinkableProviderAndIncompatibleJarWithoutStoppingOtherPlugins() throws Exception {
        install("internal-reference", 1, IdentityPluginTestJar.InternalReference.class);
        install("future-plugin", IdentityPluginApi.VERSION + 1, IdentityPluginTestJar.Provider.class);
        install("normal-plugin", 1, IdentityPluginTestJar.Provider.class);
        var defaults = Timeouts.defaults();
        try (var registry = new IdentityPluginRegistry(List.of(
                config("internal-reference", REDIRECT, defaults, Map.of()),
                config("future-plugin", REDIRECT, defaults, Map.of()),
                config("normal-plugin", REDIRECT, defaults, Map.of()),
                config("missing-directory", REDIRECT, defaults, Map.of())), root, "")) {
            var internal = state(registry, "internal-reference");
            assertEquals(LoadStatus.FAILED, internal.status());
            assertTrue(internal.reason().contains("io.ontomato.dataengine.config.DataRagConfig"), internal.reason());
            var future = state(registry, "future-plugin");
            assertEquals(LoadStatus.INCOMPATIBLE, future.status());
            assertTrue(future.reason().contains("Incompatible"));
            assertNotEquals(Integer.toString(future.expectedApiVersion()), future.declaredApiVersion());
            assertEquals(LoadStatus.MISSING, state(registry, "missing-directory").status());
            assertEquals("normal-plugin", registry.publicProviders().redirectProviders().getFirst().id());
        }
    }

    @Test
    void createAndPasswordTimeOutIndependentlyAndActiveInstanceCloses() throws Exception {
        install("blocked-create", 1, IdentityPluginTestJar.Provider.class);
        install("blocked-call", 1, IdentityPluginTestJar.Provider.class);
        var startGate = new CountDownLatch(1);
        var callGate = new CountDownLatch(1);
        var entered = new CountDownLatch(1);
        var closed = new CountDownLatch(1);
        try (var registry = new IdentityPluginRegistry(List.of(
                config("blocked-create", REDIRECT, new Timeouts(80, 5000, 5000, 5000, 5000),
                        Map.of("createGate", startGate)),
                config("blocked-call", PASSWORD, new Timeouts(5000, 80, 5000, 5000, 5000),
                        Map.of("callGate", callGate, "entered", entered, "closed", closed))), root, "")) {
            var failed = state(registry, "blocked-create");
            assertEquals(LoadStatus.FAILED, failed.status());
            assertTrue(failed.reason().contains("create exceeded"));
            assertEquals(LoadStatus.READY, state(registry, "blocked-call").status());
            assertEquals("PLUGIN_TIMEOUT", assertThrows(IdentityPluginException.class,
                    () -> registry.verifyPassword("blocked-call", "user", "example")).errorCode());
            assertTrue(entered.await(1, TimeUnit.SECONDS));
        } finally {
            startGate.countDown();
            callGate.countDown();
        }
        assertTrue(closed.await(1, TimeUnit.SECONDS));
    }

    @Test
    void preservesBoundedPluginFailureReasonInOperatorReasonAndServerLogWhileHidingFromPublicReason() throws Exception {
        install("create-fail", 1, IdentityPluginTestJar.Provider.class);
        install("dir-fail", 1, IdentityPluginTestJar.Provider.class);
        install("dir-blank", 1, IdentityPluginTestJar.Provider.class);
        install("dir-long", 1, IdentityPluginTestJar.Provider.class);

        String chineseReason = "Visible scope has member without visible department: please add department to app scope";
        String overlongReason = "prefix-" + "x".repeat(IdentityPluginRuntime.MAX_FAILURE_DETAIL_LENGTH + 120) + "-TAIL_MUST_BE_TRUNCATED";
        String multilineReason = "line1\r\n  line2\t\u0000line3";
        Supplier<RuntimeException> createFail = () -> new IllegalStateException(multilineReason);
        Supplier<RuntimeException> dirFail = () -> new IllegalStateException(chineseReason);
        Supplier<RuntimeException> dirBlank = () -> new IllegalStateException("   \r\n\t ");
        Supplier<RuntimeException> dirLong = () -> new IllegalStateException(overlongReason);

        List<String> logged = new CopyOnWriteArrayList<>();
        Logger rootLogger = (Logger) LogManager.getRootLogger();
        String runtimeLoggerName = IdentityPluginRuntime.class.getName();
        AbstractAppender appender = new AbstractAppender("test-identity-runtime", null, null, true, Property.EMPTY_ARRAY) {
            @Override
            public void append(LogEvent event) {
                if (runtimeLoggerName.equals(event.getLoggerName())) {
                    logged.add(event.getLevel() + " " + event.getMessage().getFormattedMessage());
                }
            }
        };
        appender.start();
        rootLogger.addAppender(appender);
        try (var registry = new IdentityPluginRegistry(List.of(
                config("create-fail", REDIRECT, Timeouts.defaults(), Map.of("createFailure", createFail)),
                config("dir-fail", DIRECTORY, Timeouts.defaults(), Map.of("directoryFailure", dirFail)),
                config("dir-blank", DIRECTORY, Timeouts.defaults(), Map.of("directoryFailure", dirBlank)),
                config("dir-long", DIRECTORY, Timeouts.defaults(), Map.of("directoryFailure", dirLong))), root, "")) {

            // Startup failure preserves exception class and normalized single-line reason.
            var failedCreate = state(registry, "create-fail");
            assertEquals(LoadStatus.FAILED, failedCreate.status());
            assertEquals("Identity plugin [create-fail] create failed (IllegalStateException): line1 line2 line3",
                    failedCreate.reason());

            // Normal plugin failure keeps class + reason in operatorReason and server log, never in public getReason().
            IdentityPluginException ex = assertThrows(IdentityPluginException.class,
                    () -> registry.readDirectory("dir-fail", Set.of("A")));
            assertEquals("PLUGIN_CALL_FAILED", ex.errorCode());
            assertEquals(502, ex.getStatusCode().value());
            assertEquals("Identity plugin [dir-fail] readDirectory failed (IllegalStateException): " + chineseReason,
                    ex.operatorReason());
            assertEquals(IdentityPluginRuntime.PUBLIC_UNAVAILABLE_MESSAGE, ex.getReason());
            assertFalse(ex.getReason().contains(chineseReason));
            assertFalse(ex.getReason().contains("IllegalStateException"));

            // Blank/null exception message omits trailing colon.
            IdentityPluginException blankEx = assertThrows(IdentityPluginException.class,
                    () -> registry.readDirectory("dir-blank", Set.of("A")));
            assertEquals("Identity plugin [dir-blank] readDirectory failed (IllegalStateException)",
                    blankEx.operatorReason());
            assertEquals(IdentityPluginRuntime.PUBLIC_UNAVAILABLE_MESSAGE, blankEx.getReason());

            // Overlong message is bounded and ends with ellipsis, never dumping the tail into response or log.
            IdentityPluginException longEx = assertThrows(IdentityPluginException.class,
                    () -> registry.readDirectory("dir-long", Set.of("A")));
            String prefix = "Identity plugin [dir-long] readDirectory failed (IllegalStateException): ";
            assertTrue(longEx.operatorReason().startsWith(prefix + "prefix-"));
            assertTrue(longEx.operatorReason().endsWith("..."));
            assertFalse(longEx.operatorReason().contains("TAIL_MUST_BE_TRUNCATED"));
            assertEquals(IdentityPluginRuntime.MAX_FAILURE_DETAIL_LENGTH,
                    longEx.operatorReason().substring(prefix.length()).codePointCount(
                            0, longEx.operatorReason().length() - prefix.length()));

            // Verify server logs recorded all four failures with plugin ID, operation, class name and bounded reason.
            assertTrue(logged.stream().anyMatch(line -> line.contains(Level.ERROR.name())
                    && line.contains("Identity plugin [create-fail] create failed (IllegalStateException): line1 line2 line3")));
            assertTrue(logged.stream().anyMatch(line -> line.contains(Level.ERROR.name())
                    && line.contains("Identity plugin [dir-fail] readDirectory failed (IllegalStateException): " + chineseReason)));
            assertTrue(logged.stream().anyMatch(line -> line.contains(Level.ERROR.name())
                    && line.contains("Identity plugin [dir-blank] readDirectory failed (IllegalStateException)")));
            assertTrue(logged.stream().anyMatch(line -> line.contains(Level.ERROR.name())
                    && line.contains("Identity plugin [dir-long] readDirectory failed (IllegalStateException): prefix-")
                    && line.endsWith("...")
                    && !line.contains("TAIL_MUST_BE_TRUNCATED")));
        } finally {
            rootLogger.removeAppender(appender);
            appender.stop();
        }
    }

    @Test
    void sanitizeDetailHandlesBoundariesControlCharsSurrogatesAndDoesNotRedactArbitraryWords() {
        assertEquals("", IdentityPluginRuntime.sanitizeDetail(null));
        assertEquals("", IdentityPluginRuntime.sanitizeDetail(""));
        assertEquals("", IdentityPluginRuntime.sanitizeDetail(" \r\n\t\u0000\u001B "));

        String exact = "a".repeat(IdentityPluginRuntime.MAX_FAILURE_DETAIL_LENGTH);
        assertEquals(exact, IdentityPluginRuntime.sanitizeDetail(exact));
        assertEquals(exact, IdentityPluginRuntime.sanitizeDetail("  " + exact + "\r\n"));

        String over = "a".repeat(IdentityPluginRuntime.MAX_FAILURE_DETAIL_LENGTH + 1);
        String bounded = IdentityPluginRuntime.sanitizeDetail(over);
        assertEquals(IdentityPluginRuntime.MAX_FAILURE_DETAIL_LENGTH, bounded.length());
        assertTrue(bounded.endsWith("..."));

        // Surrogate pairs must never be split when truncating.
        String emojiOver = "\uD83D\uDE00".repeat(IdentityPluginRuntime.MAX_FAILURE_DETAIL_LENGTH + 5);
        String boundedEmoji = IdentityPluginRuntime.sanitizeDetail(emojiOver);
        assertEquals(IdentityPluginRuntime.MAX_FAILURE_DETAIL_LENGTH,
                boundedEmoji.codePointCount(0, boundedEmoji.length()));
        assertTrue(boundedEmoji.endsWith("..."));
        for (int i = 0; i < boundedEmoji.length(); i++) {
            char c = boundedEmoji.charAt(i);
            if (Character.isHighSurrogate(c)) {
                assertTrue(i + 1 < boundedEmoji.length() && Character.isLowSurrogate(boundedEmoji.charAt(i + 1)));
                i++;
            } else {
                assertFalse(Character.isLowSurrogate(c));
            }
        }

        // Platform does not perform heuristic secret redaction on plugin failure reasons.
        String diagnostic = "token scope missing for key department password-policy";
        assertEquals(diagnostic, IdentityPluginRuntime.sanitizeDetail(diagnostic));

        // Falls back to cause message when wrapper exception has no message of its own.
        Throwable wrapped = new IllegalStateException((String) null, new java.io.IOException("upstream reset"));
        assertEquals("upstream reset", IdentityPluginRuntime.formatFailureDetail(wrapped));
        assertEquals("", IdentityPluginRuntime.formatFailureDetail(new IllegalStateException()));
    }

    private static IdentityPluginRegistry.PluginState state(IdentityPluginRegistry registry, String id) {
        return registry.all().stream().filter(state -> state.id().equals(id)).findFirst().orElseThrow();
    }

    private void install(String id, int version, Class<?> provider) throws Exception {
        IdentityPluginTestJar.install(root, id, version, provider);
    }

    private static IdentityPluginConfig config(String id, Capability cap, Timeouts timeouts, Map<String, Object> settings) {
        return new IdentityPluginConfig(id, true, 0, Set.of(cap), timeouts, AuthPolicy.defaults(),
                DirectoryPolicy.defaults(), settings);
    }
}
