package io.ontomato.dataengine.service.identityplugin;

import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.PASSWORD;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.REDIRECT;
import static org.junit.jupiter.api.Assertions.*;

import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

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
