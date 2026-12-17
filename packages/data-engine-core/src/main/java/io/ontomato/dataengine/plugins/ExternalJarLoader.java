package io.ontomato.dataengine.plugins;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashSet;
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
    public static final String ADAPTER_TYPES_MANIFEST_HEADER = "OntoPlato-Adapter-Types";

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
            List<String> declaredApiVersions,
            boolean missingApiVersionHeader,
            int expectedApiVersion,
            String implementationVersion,
            List<String> providerClasses,
            List<String> declaredAdapterTypes,
            String problem,
            boolean incompatibleApiVersion,
            boolean hasAnyJar) {
        public boolean valid() {
            return problem == null && !providerClasses.isEmpty();
        }
    }

    public record PluginDirectory(
            String id,
            String jarName,
            List<String> providerClasses,
            URLClassLoader loader,
            String implementationVersion,
            List<String> declaredAdapterTypes) {
        public PluginDirectory(String id, String jarName, List<String> providerClasses, URLClassLoader loader) {
            this(id, jarName, providerClasses, loader, null, List.of());
        }

        public PluginDirectory(String id, String jarName, List<String> providerClasses, URLClassLoader loader,
                String implementationVersion) {
            this(id, jarName, providerClasses, loader, implementationVersion, List.of());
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

    private record JarInspection(
            Path jarPath,
            String declaredApiVersion,
            String implementationVersion,
            List<String> declaredAdapterTypes,
            List<String> providerClasses,
            Set<String> classEntries) {
        boolean isPluginJar() {
            return !providerClasses.isEmpty() || declaredApiVersion != null || !declaredAdapterTypes.isEmpty();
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
        if (root == null || Files.notExists(root, LinkOption.NOFOLLOW_LINKS)) {
            return new Discovery(List.of(), List.of());
        }
        if (Files.isSymbolicLink(root)) {
            skip(skipped, contract, root.toString(), null, null, "Plugin root directory must not be a symbolic link");
            return new Discovery(List.of(), List.copyOf(skipped));
        }
        Path realRoot;
        try {
            realRoot = root.toRealPath();
        } catch (IOException e) {
            skip(skipped, contract, root.toString(), null, null, "Cannot resolve plugin root directory: " + e.getMessage());
            return new Discovery(List.of(), List.copyOf(skipped));
        }
        ClassLoader parent = newFilteredParent(applicationLoader, visibleParentPackage);
        try (var entries = Files.list(root)) {
            for (Path entry : entries.sorted().toList()) {
                String entryName = entry.getFileName().toString();
                if (entryName.startsWith(".")) {
                    continue;
                }
                if (Files.isSymbolicLink(entry)) {
                    skip(skipped, contract, entryName, null, null,
                            "Symbolic link is not allowed as a plugin directory");
                    continue;
                }
                if (Files.isDirectory(entry, LinkOption.NOFOLLOW_LINKS)) {
                    inspectDirectory(entry, realRoot, contract, parent, directories, skipped);
                } else if (Files.isRegularFile(entry, LinkOption.NOFOLLOW_LINKS) && isJar(entry)) {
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
     * Enforces symlink/real-path containment, manifest SPI version headers, service declarations,
     * and presence of declared provider {@code .class} entries.
     */
    public static DirectoryInspection inspectDirectoryReadOnly(Path directory, Contract contract) {
        String id = directory.getFileName() == null ? directory.toString() : directory.getFileName().toString();
        String jarName = null;
        String declaredApi = null;
        String implVersion = null;
        List<String> providers = new ArrayList<>();
        Set<String> declaredTypes = new LinkedHashSet<>();
        Set<String> declaredApiVersions = new LinkedHashSet<>();
        Set<String> allClassEntries = new HashSet<>();
        boolean hasAnyJar = false;
        boolean missingApiVersionHeader = false;
        String firstProblem = null;
        String firstProblemJar = null;
        String firstProblemDeclaredApi = null;
        boolean anyIncompatibleApi = false;

        if (Files.isSymbolicLink(directory)) {
            return invalidInspection(id, null, null, List.of(), false, contract.version(), null, List.of(), List.of(),
                    "Symbolic link is not allowed as a plugin directory", false, false);
        }
        Path realDir;
        try {
            realDir = directory.toRealPath();
            String treeProblem = validateDirectoryTree(directory, realDir);
            if (treeProblem != null) {
                return invalidInspection(id, null, null, List.of(), false, contract.version(), null, List.of(), List.of(),
                        treeProblem, false, false);
            }
        } catch (IOException e) {
            return invalidInspection(id, null, null, List.of(), false, contract.version(), null, List.of(), List.of(),
                    "Cannot inspect plugin directory: " + e.getMessage(), false, false);
        }

        try (var entries = Files.list(directory)) {
            for (Path jar : entries
                    .filter(entry -> Files.isRegularFile(entry, LinkOption.NOFOLLOW_LINKS))
                    .filter(ExternalJarLoader::isJar)
                    .sorted(Comparator.naturalOrder()).toList()) {
                if (!realDir.equals(jar.toRealPath().getParent())) {
                    return invalidInspection(id, jar.getFileName().toString(), null, List.of(), false, contract.version(), null,
                            List.of(), List.of(), "JAR file escapes plugin directory: " + jar.getFileName(), false, true);
                }
                hasAnyJar = true;
                JarInspection inspection;
                try {
                    inspection = inspectJar(jar, contract, true);
                } catch (IOException e) {
                    return invalidInspection(id, jar.getFileName().toString(), null, List.of(), false, contract.version(), null,
                            List.of(), List.of(), "Unreadable jar archive: " + e.getMessage(), false, true);
                }
                allClassEntries.addAll(inspection.classEntries());
                if (!inspection.isPluginJar()) {
                    continue;
                }
                String currentJar = jar.getFileName().toString();
                String currentDeclaredApi = inspection.declaredApiVersion();
                jarName = currentJar;
                declaredApi = currentDeclaredApi;
                if (inspection.implementationVersion() != null) {
                    implVersion = inspection.implementationVersion();
                }
                if (currentDeclaredApi == null || currentDeclaredApi.isBlank()) {
                    missingApiVersionHeader = true;
                    if (firstProblem == null) {
                        firstProblem = "Missing required manifest header " + contract.manifestHeader();
                        firstProblemJar = currentJar;
                        firstProblemDeclaredApi = null;
                    }
                    continue;
                }
                declaredApiVersions.add(currentDeclaredApi);
                if (!matchesVersion(currentDeclaredApi, contract.version())) {
                    anyIncompatibleApi = true;
                    if (firstProblem == null) {
                        firstProblem = "Incompatible " + contract.kind() + " API version: plugin declares "
                                + currentDeclaredApi + ", expected " + contract.version();
                        firstProblemJar = currentJar;
                        firstProblemDeclaredApi = currentDeclaredApi;
                    }
                    continue;
                }
                if (inspection.providerClasses().isEmpty()) {
                    if (firstProblem == null) {
                        firstProblem = "Missing " + contract.serviceResource() + " entries";
                        firstProblemJar = currentJar;
                        firstProblemDeclaredApi = currentDeclaredApi;
                    }
                    continue;
                }
                providers.addAll(inspection.providerClasses());
                declaredTypes.addAll(inspection.declaredAdapterTypes());
            }
        } catch (IOException e) {
            return invalidInspection(id, jarName, declaredApi, List.copyOf(declaredApiVersions), missingApiVersionHeader,
                    contract.version(), implVersion, List.of(), List.of(),
                    "Cannot inspect plugin directory: " + e.getMessage(), false, hasAnyJar);
        }
        List<String> collectedApis = List.copyOf(declaredApiVersions);
        if (firstProblem != null) {
            return invalidInspection(id, firstProblemJar, firstProblemDeclaredApi, collectedApis, missingApiVersionHeader,
                    contract.version(), implVersion, List.of(), List.of(),
                    firstProblem, anyIncompatibleApi, hasAnyJar);
        }
        if (!hasAnyJar) {
            return invalidInspection(id, null, null, List.of(), false, contract.version(), null, List.of(), List.of(),
                    "No JAR files found in plugin directory", false, false);
        }
        if (providers.isEmpty()) {
            return invalidInspection(id, jarName, declaredApi, collectedApis, missingApiVersionHeader,
                    contract.version(), implVersion, List.of(),
                    List.copyOf(declaredTypes), "No " + contract.kind() + " plugin provider declared in directory", false, true);
        }
        Set<String> uniqueProviders = new LinkedHashSet<>(providers);
        if (uniqueProviders.size() != providers.size()) {
            return invalidInspection(id, jarName, declaredApi, collectedApis, missingApiVersionHeader,
                    contract.version(), implVersion,
                    List.copyOf(providers), List.copyOf(declaredTypes),
                    "Duplicate SPI provider class declared in " + contract.serviceResource(), false, true);
        }
        for (String provider : providers) {
            String classEntry = provider.replace('.', '/') + ".class";
            if (!allClassEntries.contains(classEntry)) {
                return invalidInspection(id, jarName, declaredApi, collectedApis, missingApiVersionHeader,
                        contract.version(), implVersion,
                        List.copyOf(providers), List.copyOf(declaredTypes),
                        "Declared provider class not found in plugin JARs: " + provider, false, true);
            }
        }
        return new DirectoryInspection(
                id,
                jarName,
                declaredApi,
                collectedApis,
                missingApiVersionHeader,
                contract.version(),
                implVersion,
                List.copyOf(providers),
                List.copyOf(declaredTypes),
                null,
                false,
                true);
    }

    private static DirectoryInspection invalidInspection(
            String id,
            String jarName,
            String declaredApi,
            List<String> declaredApiVersions,
            boolean missingApiVersionHeader,
            int expectedApiVersion,
            String implVersion,
            List<String> providers,
            List<String> declaredTypes,
            String problem,
            boolean incompatibleApiVersion,
            boolean hasAnyJar) {
        return new DirectoryInspection(id, jarName, declaredApi, declaredApiVersions, missingApiVersionHeader,
                expectedApiVersion, implVersion, providers, declaredTypes, problem, incompatibleApiVersion, hasAnyJar);
    }

    static String validateDirectoryTree(Path directory, Path realDir) throws IOException {
        long totalBytes = 0L;
        try (var walk = Files.walk(directory)) {
            for (Path entry : walk.toList()) {
                if (Files.isSymbolicLink(entry)) {
                    String rel = directory.relativize(entry).toString().replace('\\', '/');
                    return "Symbolic link is not allowed in plugin directory: "
                            + (rel.isEmpty() ? directory.getFileName() : rel);
                }
                Path realEntry = entry.toRealPath();
                if (!realEntry.startsWith(realDir)) {
                    String rel = directory.relativize(entry).toString().replace('\\', '/');
                    return "Plugin entry escapes plugin directory: " + rel;
                }
                if (Files.isRegularFile(entry, LinkOption.NOFOLLOW_LINKS)) {
                    totalBytes += Files.size(entry);
                    if (totalBytes > MarketPluginDirectory.MAX_PACKAGE_BYTES) {
                        return "Plugin directory exceeds the 256 MiB market package size limit";
                    }
                } else if (!Files.isDirectory(entry, LinkOption.NOFOLLOW_LINKS)) {
                    String rel = directory.relativize(entry).toString().replace('\\', '/');
                    return "Unsupported special file in plugin directory: " + rel;
                }
            }
        }
        return null;
    }

    private static boolean canSeeResource(String name, Predicate<String> visibleParentPackage) {
        String path = name.startsWith("META-INF/services/")
                ? name.substring("META-INF/services/".length()).replace('.', '/') : name;
        int separator = path.lastIndexOf('/');
        return visibleParentPackage.test(separator < 0 ? "" : path.substring(0, separator).replace('/', '.'));
    }

    private static void inspectDirectory(Path directory, Path realRoot, Contract contract, ClassLoader parent,
            List<PluginDirectory> directories, List<Skipped> skipped) {
        String id = directory.getFileName().toString();
        String jarName = null;
        String implVersion = null;
        List<String> providers = new ArrayList<>();
        Set<String> declaredTypes = new LinkedHashSet<>();
        List<URL> urls = new ArrayList<>();
        try {
            Path realDir = directory.toRealPath();
            if (!realRoot.equals(realDir.getParent())) {
                skip(skipped, contract, id, null, null, "Plugin directory escapes plugin root");
                return;
            }
            String treeProblem = validateDirectoryTree(directory, realDir);
            if (treeProblem != null) {
                skip(skipped, contract, id, null, null, treeProblem);
                return;
            }
            try (var entries = Files.list(directory)) {
                for (Path jar : entries
                        .filter(entry -> Files.isRegularFile(entry, LinkOption.NOFOLLOW_LINKS))
                        .filter(ExternalJarLoader::isJar)
                        .sorted(Comparator.naturalOrder()).toList()) {
                    if (!realDir.equals(jar.toRealPath().getParent())) {
                        skip(skipped, contract, id, jar.getFileName().toString(), null,
                                "JAR file escapes plugin directory: " + jar.getFileName());
                        return;
                    }
                    JarInspection inspection;
                    try {
                        inspection = inspectJar(jar, contract, false);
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
                    declaredTypes.addAll(inspection.declaredAdapterTypes());
                }
            }
            if (providers.isEmpty()) {
                if (!urls.isEmpty()) {
                    log.warn("[{}-plugin] No provider declared in {}", contract.kind(), directory);
                }
                return;
            }
            directories.add(new PluginDirectory(
                    id,
                    jarName,
                    List.copyOf(providers),
                    new URLClassLoader(contract.kind() + "-plugin-" + id, urls.toArray(URL[]::new), parent),
                    implVersion,
                    List.copyOf(declaredTypes)));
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

    private static JarInspection inspectJar(Path jarPath, Contract contract, boolean collectClassEntries)
            throws IOException {
        try (ZipFile zip = new ZipFile(jarPath.toFile())) {
            String declaredApi = null;
            String implVersion = null;
            List<String> declaredAdapterTypes = new ArrayList<>();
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
                    if ("adapter".equals(contract.kind())) {
                        String rawTypes = manifest.getMainAttributes().getValue(ADAPTER_TYPES_MANIFEST_HEADER);
                        if (rawTypes != null && !rawTypes.isBlank()) {
                            for (String token : rawTypes.split(",")) {
                                String trimmed = token.trim();
                                if (!trimmed.isEmpty()) {
                                    declaredAdapterTypes.add(trimmed);
                                }
                            }
                        }
                    }
                }
            }

            Set<String> classEntries = new HashSet<>();
            if (collectClassEntries) {
                var entries = zip.entries();
                while (entries.hasMoreElements()) {
                    ZipEntry entry = entries.nextElement();
                    if (!entry.isDirectory() && entry.getName().endsWith(".class")) {
                        classEntries.add(entry.getName());
                    }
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
            return new JarInspection(
                    jarPath,
                    declaredApi,
                    implVersion,
                    List.copyOf(declaredAdapterTypes),
                    List.copyOf(providerClasses),
                    classEntries);
        }
    }
}
