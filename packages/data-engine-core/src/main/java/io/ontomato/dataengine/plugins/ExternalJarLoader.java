package io.ontomato.dataengine.plugins;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.function.Predicate;
import java.util.jar.Attributes;
import java.util.jar.Manifest;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

import lombok.extern.slf4j.Slf4j;

/** Discovers external SPI implementations without running plugin code during inspection. */
@Slf4j
public final class ExternalJarLoader {
    private ExternalJarLoader() {}

    public record Contract(String kind, int version, String manifestHeader, Class<?> spi) {
        public String serviceResource() {
            return "META-INF/services/" + spi.getName();
        }
    }

    public record Skipped(String pluginDir, String jarName, String declaredApiVersion, int expectedApiVersion,
            String reason) {}

    public record DirectoryInspection(
            String id,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            String implementationVersion,
            List<String> providerClasses,
            String problem,
            boolean incompatibleApiVersion,
            boolean hasAnyJar) {
        public boolean valid() {
            return problem == null && !providerClasses.isEmpty();
        }
    }

    public record PluginDirectory(String id, String jarName, List<String> providerClasses, URLClassLoader loader,
            String implementationVersion) {
        public PluginDirectory(String id, String jarName, List<String> providerClasses, URLClassLoader loader) {
            this(id, jarName, providerClasses, loader, null);
        }

        public <T> T instantiate(String className, Class<T> spi) throws ReflectiveOperationException {
            Class<?> provider = Class.forName(className, false, loader);
            if (provider.getClassLoader() != loader || !spi.isAssignableFrom(provider)) {
                throw new IllegalStateException(className + " must implement " + spi.getName()
                        + " and be defined by plugin directory " + id);
            }
            return provider.asSubclass(spi).getDeclaredConstructor().newInstance();
        }
    }

    public record Discovery(List<PluginDirectory> directories, List<Skipped> skipped) {}

    private record JarInspection(Path jarPath, String declaredApiVersion, String implementationVersion,
            List<String> providerClasses, Set<String> classEntries) {
        boolean isPluginJar() {
            return !providerClasses.isEmpty() || declaredApiVersion != null;
        }
    }

    /**
     * The predicate defines which packages can be resolved by the application parent. Java's platform
     * loader remains the parent of the filter so JDK classes and platform modules are still visible.
     */
    public static Discovery discover(Path root, Contract contract, ClassLoader applicationLoader,
            Predicate<String> visibleParentPackage) {
        List<PluginDirectory> directories = new ArrayList<>();
        List<Skipped> skipped = new ArrayList<>();
        if (root == null || Files.notExists(root)) {
            return new Discovery(List.of(), List.of());
        }
        ClassLoader parent = newFilteredParent(applicationLoader, visibleParentPackage);
        try (var entries = Files.list(root)) {
            for (Path entry : entries.sorted().toList()) {
                String entryName = entry.getFileName().toString();
                if (entryName.startsWith(".")) {
                    continue;
                }
                if (Files.isDirectory(entry)) {
                    inspectDirectory(entry, contract, parent, directories, skipped);
                } else if (isJar(entry)) {
                    log.warn("[{}-plugin] Put JAR {} in a plugin subdirectory", contract.kind(), entry);
                }
            }
        } catch (IOException e) {
            skip(skipped, contract, root.toString(), null, null, "Cannot scan plugin directory: " + e.getMessage());
        }
        return new Discovery(List.copyOf(directories), List.copyOf(skipped));
    }

    public static ClassLoader newFilteredParent(ClassLoader applicationLoader, Predicate<String> visibleParentPackage) {
        return new ClassLoader(ClassLoader.getPlatformClassLoader()) {
            @Override
            protected Class<?> findClass(String name) throws ClassNotFoundException {
                int separator = name.lastIndexOf('.');
                if (visibleParentPackage.test(separator < 0 ? "" : name.substring(0, separator))) {
                    return applicationLoader.loadClass(name);
                }
                throw new ClassNotFoundException(name);
            }

            @Override
            protected URL findResource(String name) {
                return canSeeResource(name, visibleParentPackage) ? applicationLoader.getResource(name) : null;
            }

            @Override
            protected java.util.Enumeration<URL> findResources(String name) throws IOException {
                return canSeeResource(name, visibleParentPackage) ? applicationLoader.getResources(name)
                        : java.util.Collections.emptyEnumeration();
            }
        };
    }

    /**
     * Inspects a single plugin subdirectory without creating a classloader or executing plugin code.
     */
    public static DirectoryInspection inspectDirectoryReadOnly(Path directory, Contract contract) {
        String id = directory.getFileName() == null ? directory.toString() : directory.getFileName().toString();
        String jarName = null;
        String declaredApi = null;
        String implVersion = null;
        List<String> providers = new ArrayList<>();
        Set<String> allClassEntries = new HashSet<>();
        boolean hasAnyJar = false;
        try (var entries = Files.list(directory)) {
            for (Path jar : entries.filter(Files::isRegularFile).filter(ExternalJarLoader::isJar)
                    .sorted(Comparator.naturalOrder()).toList()) {
                hasAnyJar = true;
                JarInspection inspection;
                try {
                    inspection = inspectJar(jar, contract);
                } catch (IOException e) {
                    return new DirectoryInspection(id, jar.getFileName().toString(), null, contract.version(), null,
                            List.of(), "Unreadable jar archive: " + e.getMessage(), false, true);
                }
                allClassEntries.addAll(inspection.classEntries());
                if (!inspection.isPluginJar()) {
                    continue;
                }
                jarName = jar.getFileName().toString();
                declaredApi = inspection.declaredApiVersion();
                if (inspection.implementationVersion() != null) {
                    implVersion = inspection.implementationVersion();
                }
                if (declaredApi == null || declaredApi.isBlank()) {
                    return new DirectoryInspection(id, jarName, null, contract.version(), implVersion, List.of(),
                            "Missing required manifest header " + contract.manifestHeader(), false, true);
                }
                if (!matchesVersion(declaredApi, contract.version())) {
                    return new DirectoryInspection(id, jarName, declaredApi, contract.version(), implVersion, List.of(),
                            "Incompatible " + contract.kind() + " API version: plugin declares " + declaredApi
                                    + ", expected " + contract.version(),
                            true, true);
                }
                if (inspection.providerClasses().isEmpty()) {
                    return new DirectoryInspection(id, jarName, declaredApi, contract.version(), implVersion, List.of(),
                            "Missing " + contract.serviceResource() + " entries", false, true);
                }
                providers.addAll(inspection.providerClasses());
            }
        } catch (IOException e) {
            return new DirectoryInspection(id, jarName, declaredApi, contract.version(), implVersion, List.of(),
                    "Cannot inspect plugin directory: " + e.getMessage(), false, hasAnyJar);
        }
        if (!hasAnyJar) {
            return new DirectoryInspection(id, null, null, contract.version(), null, List.of(),
                    "No JAR files found in plugin directory", false, false);
        }
        if (providers.isEmpty()) {
            return new DirectoryInspection(id, jarName, declaredApi, contract.version(), implVersion, List.of(),
                    "No " + contract.kind() + " plugin provider declared in directory", false, true);
        }
        for (String provider : providers) {
            String classEntry = provider.replace('.', '/') + ".class";
            if (!allClassEntries.contains(classEntry)) {
                return new DirectoryInspection(id, jarName, declaredApi, contract.version(), implVersion,
                        List.copyOf(providers), "Declared provider class not found in plugin JARs: " + provider,
                        false, true);
            }
        }
        return new DirectoryInspection(id, jarName, declaredApi, contract.version(), implVersion,
                List.copyOf(providers), null, false, true);
    }

    /** Creates an isolated classloader for a single already-inspected plugin subdirectory. */
    public static URLClassLoader openDirectoryClassLoader(Path directory, Contract contract,
            ClassLoader applicationLoader, Predicate<String> visibleParentPackage) throws IOException {
        String id = directory.getFileName() == null ? "temp" : directory.getFileName().toString();
        List<URL> urls = new ArrayList<>();
        try (var entries = Files.list(directory)) {
            for (Path jar : entries.filter(Files::isRegularFile).filter(ExternalJarLoader::isJar)
                    .sorted(Comparator.naturalOrder()).toList()) {
                urls.add(jar.toUri().toURL());
            }
        }
        ClassLoader parent = newFilteredParent(applicationLoader, visibleParentPackage);
        return new URLClassLoader(contract.kind() + "-plugin-inspect-" + id, urls.toArray(URL[]::new), parent);
    }

    private static boolean canSeeResource(String name, Predicate<String> visibleParentPackage) {
        String path = name.startsWith("META-INF/services/")
                ? name.substring("META-INF/services/".length()).replace('.', '/') : name;
        int separator = path.lastIndexOf('/');
        return visibleParentPackage.test(separator < 0 ? "" : path.substring(0, separator).replace('/', '.'));
    }

    private static void inspectDirectory(Path directory, Contract contract, ClassLoader parent,
            List<PluginDirectory> directories, List<Skipped> skipped) {
        String id = directory.getFileName().toString();
        String jarName = null;
        String implVersion = null;
        List<String> providers = new ArrayList<>();
        List<URL> urls = new ArrayList<>();
        try (var entries = Files.list(directory)) {
            for (Path jar : entries.filter(Files::isRegularFile).filter(ExternalJarLoader::isJar)
                    .sorted(Comparator.naturalOrder()).toList()) {
                JarInspection inspection;
                try {
                    inspection = inspectJar(jar, contract);
                } catch (IOException e) {
                    skip(skipped, contract, id, jar.getFileName().toString(), null,
                            "Unreadable jar archive: " + e.getMessage());
                    return;
                }
                urls.add(jar.toUri().toURL());
                if (!inspection.isPluginJar()) {
                    continue;
                }
                String declared = inspection.declaredApiVersion();
                jarName = jar.getFileName().toString();
                if (inspection.implementationVersion() != null) {
                    implVersion = inspection.implementationVersion();
                }
                if (declared == null || declared.isBlank()) {
                    skip(skipped, contract, id, jarName, null,
                            "Missing required manifest header " + contract.manifestHeader());
                    return;
                }
                if (!matchesVersion(declared, contract.version())) {
                    skip(skipped, contract, id, jarName, declared, "Incompatible " + contract.kind()
                            + " API version: plugin declares " + declared + ", expected " + contract.version());
                    return;
                }
                if (inspection.providerClasses().isEmpty()) {
                    skip(skipped, contract, id, jarName, declared,
                            "Missing " + contract.serviceResource() + " entries");
                    return;
                }
                providers.addAll(inspection.providerClasses());
            }
            if (providers.isEmpty()) {
                if (!urls.isEmpty()) {
                    log.warn("[{}-plugin] No provider declared in {}", contract.kind(), directory);
                }
                return;
            }
            directories.add(new PluginDirectory(id, jarName, List.copyOf(providers), new URLClassLoader(
                    contract.kind() + "-plugin-" + id, urls.toArray(URL[]::new), parent), implVersion));
        } catch (IOException e) {
            skip(skipped, contract, id, jarName, null, "Cannot inspect plugin directory: " + e.getMessage());
        }
    }

    private static boolean matchesVersion(String version, int expected) {
        try {
            return Integer.parseInt(version) == expected;
        } catch (NumberFormatException e) {
            return false;
        }
    }

    private static void skip(List<Skipped> skipped, Contract contract, String id, String jar, String declared,
            String reason) {
        skipped.add(new Skipped(id, jar, declared, contract.version(), reason));
        log.error("[{}-plugin] Skipped directory '{}' (jar '{}'): {}", contract.kind(), id, jar, reason);
    }

    public static void close(URLClassLoader loader) {
        try {
            loader.close();
        } catch (IOException e) {
            log.error("Cannot close plugin classloader {}", loader.getName(), e);
        }
    }

    private static boolean isJar(Path path) {
        String name = path.getFileName().toString().toLowerCase(java.util.Locale.ROOT);
        return !name.startsWith("._") && name.endsWith(".jar");
    }

    private static JarInspection inspectJar(Path jarPath, Contract contract) throws IOException {
        try (ZipFile zip = new ZipFile(jarPath.toFile())) {
            String declaredApi = null;
            String implVersion = null;
            ZipEntry manifestEntry = zip.getEntry("META-INF/MANIFEST.MF");
            if (manifestEntry != null) {
                try (var in = zip.getInputStream(manifestEntry)) {
                    Manifest manifest = new Manifest(in);
                    String value = manifest.getMainAttributes().getValue(contract.manifestHeader());
                    if (value != null) {
                        declaredApi = value.trim();
                    }
                    String impl = manifest.getMainAttributes().getValue(Attributes.Name.IMPLEMENTATION_VERSION);
                    if (impl != null && !impl.isBlank()) {
                        implVersion = impl.trim();
                    }
                }
            }

            Set<String> classEntries = new HashSet<>();
            var entries = zip.entries();
            while (entries.hasMoreElements()) {
                ZipEntry entry = entries.nextElement();
                if (!entry.isDirectory() && entry.getName().endsWith(".class")) {
                    classEntries.add(entry.getName());
                }
            }

            List<String> providerClasses = new ArrayList<>();
            ZipEntry serviceEntry = zip.getEntry(contract.serviceResource());
            if (serviceEntry != null) {
                try (BufferedReader reader = new BufferedReader(
                        new InputStreamReader(zip.getInputStream(serviceEntry), StandardCharsets.UTF_8))) {
                    String line;
                    while ((line = reader.readLine()) != null) {
                        int comment = line.indexOf('#');
                        if (comment >= 0) {
                            line = line.substring(0, comment);
                        }
                        String trimmed = line.trim();
                        if (!trimmed.isEmpty()) {
                            providerClasses.add(trimmed);
                        }
                    }
                }
            }
            return new JarInspection(jarPath, declaredApi, implVersion, List.copyOf(providerClasses),
                    Set.copyOf(classEntries));
        }
    }

}
