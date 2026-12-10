package io.ontomato.dataengine.service.identityplugin;

import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;
import java.util.jar.Attributes;
import java.util.jar.JarEntry;
import java.util.jar.JarOutputStream;
import java.util.jar.Manifest;

import io.ontomato.dataengine.identity.spi.DirectorySnapshot;
import io.ontomato.dataengine.identity.spi.IdentityPlugin;
import io.ontomato.dataengine.identity.spi.IdentityPluginApi;

public final class IdentityPluginTestJar {
    private IdentityPluginTestJar() {}

    static void install(Path root, String id, int apiVersion, Class<?> provider) throws IOException {
        Path directory = Files.createDirectories(root.resolve(id));
        Manifest manifest = new Manifest();
        manifest.getMainAttributes().put(Attributes.Name.MANIFEST_VERSION, "1.0");
        manifest.getMainAttributes().putValue(IdentityPluginApi.MANIFEST_HEADER, Integer.toString(apiVersion));
        try (var archive = new JarOutputStream(Files.newOutputStream(directory.resolve(id + ".jar")), manifest)) {
            archive.putNextEntry(new JarEntry(IdentityPluginApi.SERVICE_RESOURCE));
            archive.write(provider.getName().getBytes(StandardCharsets.UTF_8));
            archive.closeEntry();
            addClass(archive, provider);
        }
    }

    private static void addClass(JarOutputStream archive, Class<?> type) throws IOException {
        String resource = type.getName().replace('.', '/') + ".class";
        archive.putNextEntry(new JarEntry(resource));
        try (var bytecode = type.getClassLoader().getResourceAsStream(resource)) {
            bytecode.transferTo(archive);
        }
        archive.closeEntry();
        for (Class<?> inner : type.getDeclaredClasses()) {
            addClass(archive, inner);
        }
    }

    /** Loaded from a JAR by production code, with only JDK and public SPI dependencies. */
    public static class Provider implements IdentityPlugin {
        @Override
        public Description describe() {
            return new Description("1.0", Map.of("en", "Test provider"), new Icon("builtin", "key", null),
                    Map.of("en", "Example sign-in"), Map.of());
        }

        @Override
        public Instance create(Map<String, Object> settings) throws InterruptedException {
            if (settings.containsKey("createGate")) {
                ((CountDownLatch) settings.get("createGate")).await();
            }
            maybeThrow(settings, "createFailure");
            return new Handlers(settings);
        }

        @SuppressWarnings("unchecked")
        static void maybeThrow(Map<String, Object> settings, String key) {
            Object raw = settings.get(key);
            if (raw instanceof Supplier<?> supplier) {
                Object value = supplier.get();
                if (value instanceof RuntimeException runtime) {
                    throw runtime;
                }
                if (value instanceof Error error) {
                    throw error;
                }
            }
        }

        public static class Handlers implements Instance, RedirectHandler {
            private final Map<String, Object> settings;
            private final Set<String> usedProofs = ConcurrentHashMap.newKeySet();

            Handlers(Map<String, Object> settings) {
                this.settings = settings;
            }

            @Override
            public Optional<PasswordHandler> password() {
                return Optional.of((loginCode, password) -> {
                    if (settings.containsKey("passwordCalls")) {
                        ((AtomicInteger) settings.get("passwordCalls")).incrementAndGet();
                    }
                    if (settings.containsKey("callGate")) {
                        ((CountDownLatch) settings.get("entered")).countDown();
                        ((CountDownLatch) settings.get("callGate")).await();
                    }
                    maybeThrow(settings, "passwordFailure");
                    return Optional.of(new VerifiedExternalIdentity(loginCode, null, null, null, null, null));
                });
            }

            @Override
            public Optional<RedirectHandler> redirect() {
                return Optional.of(this);
            }

            @Override
            public Optional<DirectoryHandler> directory() {
                if (!settings.containsKey("directoryFailure") && !Boolean.TRUE.equals(settings.get("enableDirectory"))) {
                    return Optional.empty();
                }
                return Optional.of(targetDomainIds -> {
                    maybeThrow(settings, "directoryFailure");
                    return new DirectorySnapshot("snap-test", null, List.of(), List.of(), List.of());
                });
            }

            @Override
            public BeginResult beginLogin(BeginRequest request) {
                maybeThrow(settings, "beginLoginFailure");
                String state = UUID.randomUUID().toString();
                String ua = request.userAgent() == null ? "" : request.userAgent();
                return new BeginResult(URI.create("https://login.example.com/authorize?flow=" + request.flowId()
                        + "&state=" + state + "&ua=" + java.net.URLEncoder.encode(ua, StandardCharsets.UTF_8)),
                        "flow", Map.of("state", state));
            }

            @Override
            public Optional<RedirectIdentity> completeLogin(CompleteRequest request) {
                if (settings.containsKey("redirectCalls")) {
                    ((AtomicInteger) settings.get("redirectCalls")).incrementAndGet();
                }
                maybeThrow(settings, "completeLoginFailure");
                if (!List.of(request.protocolState().get("state")).equals(request.parameters().get("state"))
                        || !usedProofs.add(request.parameters().get("proof").getFirst())) {
                    return Optional.empty();
                }
                String user = request.parameters().get("user").getFirst();
                return Optional.of(new RedirectIdentity(
                        new VerifiedExternalIdentity(user, null, null, null, null, null), null));
            }

            @Override
            public void close() {
                if (settings.containsKey("closed")) {
                    ((CountDownLatch) settings.get("closed")).countDown();
                }
            }
        }
    }

    /** The class links against the product at compile time but the plugin loader must deny it. */
    public static class InternalReference extends io.ontomato.dataengine.config.DataRagConfig implements IdentityPlugin {
        @Override public Description describe() { throw new AssertionError("This class must not link"); }
        @Override public Instance create(Map<String, Object> settings) { throw new AssertionError("This class must not link"); }
    }
}
