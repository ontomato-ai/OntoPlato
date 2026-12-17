package io.ontomato.dataengine.dataAdapter;

import java.io.Closeable;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.URLClassLoader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Driver;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.ServiceConfigurationError;
import java.util.ServiceLoader;
import java.util.Set;
import java.util.TreeMap;

import io.ontomato.dataengine.plugins.ExternalJarLoader;
import io.ontomato.dataengine.plugins.ExternalJarLoader.DirectoryInspection;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.ManifestMetadata;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.StartupSnapshot;
import lombok.extern.slf4j.Slf4j;

/**
 * Discovers and loads external data adapter plugins from {@code backend_data/adapters/<name>/}.
 *
 * <p>Each immediate subdirectory under the plugins root holds one plugin jar together with its own
 * JDBC driver and private dependencies, and receives its own isolated {@link URLClassLoader}. Every
 * plugin jar is inspected at the ZIP/manifest/bytecode level before any bytecode is loaded so an
 * incompatible or malformed plugin is reported clearly and skipped without breaking engine startup.
 * Instantiation of {@link DataAdapterProvider} happens exclusively during startup loading.</p>
 */
@Slf4j
public final class DataAdapterPluginLoader {

	public static final ExternalJarLoader.Contract CONTRACT = new ExternalJarLoader.Contract(
			"adapter", DataAdapterPluginApi.VERSION, DataAdapterPluginApi.MANIFEST_HEADER, DataAdapterProvider.class);

	public record SkippedPlugin(
			String pluginDir,
			String jarName,
			String declaredApiVersion,
			int expectedApiVersion,
			String reason) {
	}

	public record LoadedPlugin(
			String pluginDir,
			String jarName,
			String declaredApiVersion,
			int expectedApiVersion,
			List<String> providerTypes,
			String version,
			String checksum,
			String marketId) {
	}

	public record LoadResult(
			List<DataAdapterProvider> providers,
			List<SkippedPlugin> skipped,
			List<URLClassLoader> classLoaders,
			List<LoadedPlugin> loadedPlugins,
			Map<String, StartupSnapshot> startupSnapshots) implements Closeable {

		public LoadResult(
				List<DataAdapterProvider> providers,
				List<SkippedPlugin> skipped,
				List<URLClassLoader> classLoaders) {
			this(providers, skipped, classLoaders, List.of(), Map.of());
		}

		public static LoadResult empty() {
			return new LoadResult(List.of(), List.of(), List.of(), List.of(), Map.of());
		}

		@Override
		public void close() {
			for (URLClassLoader loader : classLoaders) {
				ExternalJarLoader.close(loader);
			}
		}
	}

	private record StartupDiskMeta(String checksum, ManifestMetadata manifest, List<String> rawProvides, String implVersion) {}

	private DataAdapterPluginLoader() {
	}

	public static Path resolvePluginsDir() {
		String configured = System.getProperty(DataAdapterPluginApi.PLUGINS_DIR_PROPERTY);
		if (configured == null || configured.isBlank()) {
			configured = System.getenv(DataAdapterPluginApi.PLUGINS_DIR_ENV);
		}
		if (configured != null && !configured.isBlank()) {
			return Path.of(configured.trim());
		}
		return Path.of(DataAdapterPluginApi.DEFAULT_PLUGINS_DIR);
	}

	public static LoadResult load(Path pluginsDir, Set<String> alreadyInstalledTypes, ClassLoader parentClassLoader) {
		Map<String, StartupDiskMeta> startupDisk = snapshotStartupDirectories(pluginsDir);
		var discovery = ExternalJarLoader.discover(pluginsDir, CONTRACT, parentClassLoader, packageName -> true);
		List<SkippedPlugin> skipped = new ArrayList<>();
		Map<String, StartupSnapshot> snapshots = new TreeMap<>();
		for (var failure : discovery.skipped()) {
			skipped.add(new SkippedPlugin(failure.pluginDir(), failure.jarName(), failure.declaredApiVersion(),
					failure.expectedApiVersion(), failure.reason()));
			StartupDiskMeta meta = startupDisk.get(failure.pluginDir());
			ManifestMetadata manifest = meta == null ? null : meta.manifest();
			String nativeStatus = failure.reason() != null && failure.reason().startsWith("Incompatible")
					? "INCOMPATIBLE" : "FAILED";
			snapshots.put(failure.pluginDir(), new StartupSnapshot(
					failure.pluginDir(), true, "failed", nativeStatus,
					null, null, null,
					manifest == null ? null : manifest.id(),
					MarketPluginDirectory.firstNonBlank(
							manifest == null ? null : manifest.version(),
							meta == null ? null : meta.implVersion()),
					meta == null ? null : meta.checksum(),
					failure.jarName(), failure.declaredApiVersion(), failure.expectedApiVersion(),
					failure.reason(), null, List.of()));
		}
		Set<String> claimedTypes = new HashSet<>(alreadyInstalledTypes);
		List<DataAdapterProvider> providers = new ArrayList<>();
		List<URLClassLoader> loaders = new ArrayList<>();
		List<LoadedPlugin> loadedPlugins = new ArrayList<>();
		for (var directory : discovery.directories()) {
			StartupDiskMeta meta = startupDisk.get(directory.id());
			String startupChecksum = meta == null ? null : meta.checksum();
			ManifestMetadata manifest = meta == null ? null : meta.manifest();
			String startupMarketId = manifest == null ? null : manifest.id();
			String startupVersion = MarketPluginDirectory.firstNonBlank(
					manifest == null ? null : manifest.version(),
					directory.implementationVersion());
			Map<String, DataAdapterProvider> local = new LinkedHashMap<>();
			try {
				initializeBundledJdbcDrivers(directory.id(), directory.loader());
				for (String className : directory.providerClasses()) {
					DataAdapterProvider provider = directory.instantiate(className, DataAdapterProvider.class);
					String type = provider.type();
					if (type == null || type.isBlank()) {
						throw new IllegalStateException("Provider " + className + " returned blank adapter type");
					}
					String trimmed = type.trim();
					if (claimedTypes.contains(trimmed) || local.putIfAbsent(trimmed, provider) != null) {
						throw new IllegalStateException("Duplicate data adapter type '" + trimmed
								+ "' conflicts with an already installed adapter");
					}
				}
				List<String> declaredProvidesList = meta == null ? List.of() : meta.rawProvides();
				if (!declaredProvidesList.isEmpty()) {
					Set<String> declaredProvides = new LinkedHashSet<>(declaredProvidesList);
					if (!declaredProvides.equals(local.keySet())) {
						throw new IllegalStateException("Declared manifest provides " + declaredProvides
								+ " do not match runtime DataAdapterProvider types " + local.keySet());
					}
				}
				if (!directory.declaredAdapterTypes().isEmpty()) {
					Set<String> declaredHeaderTypes = new LinkedHashSet<>(directory.declaredAdapterTypes());
					if (!declaredHeaderTypes.equals(local.keySet())) {
						throw new IllegalStateException("Declared manifest header "
								+ ExternalJarLoader.ADAPTER_TYPES_MANIFEST_HEADER + " " + declaredHeaderTypes
								+ " do not match runtime DataAdapterProvider types " + local.keySet());
					}
				}
			} catch (Throwable failure) {
				ExternalJarLoader.close(directory.loader());
				String reason = failure.getClass().getSimpleName() + ": " + failure.getMessage();
				skipped.add(new SkippedPlugin(directory.id(), directory.jarName(),
						String.valueOf(CONTRACT.version()), CONTRACT.version(), reason));
				snapshots.put(directory.id(), new StartupSnapshot(
						directory.id(), true, "failed", "FAILED",
						null, null, null,
						startupMarketId, startupVersion, startupChecksum,
						directory.jarName(), String.valueOf(CONTRACT.version()), CONTRACT.version(),
						reason, null, List.of()));
				log.error("[adapter-plugin] Failed to load plugin directory '{}': {}", directory.id(), reason, failure);
				continue;
			}
			List<String> providerTypes = List.copyOf(local.keySet());
			claimedTypes.addAll(local.keySet());
			providers.addAll(local.values());
			loaders.add(directory.loader());
			loadedPlugins.add(new LoadedPlugin(
					directory.id(), directory.jarName(), String.valueOf(CONTRACT.version()), CONTRACT.version(),
					providerTypes, startupVersion, startupChecksum, startupMarketId));
			snapshots.put(directory.id(), new StartupSnapshot(
					directory.id(), true, "loaded", "LOADED",
					startupMarketId, startupVersion, startupChecksum,
					startupMarketId, startupVersion, startupChecksum,
					directory.jarName(), String.valueOf(CONTRACT.version()), CONTRACT.version(),
					null, null, providerTypes));
			log.info("[adapter-plugin] Loaded external adapter plugin '{}' (API v{}, types={})",
					directory.id(), CONTRACT.version(), local.keySet());
		}
		for (var entry : startupDisk.entrySet()) {
			String dirId = entry.getKey();
			if (!snapshots.containsKey(dirId)) {
				DirectoryInspection inspection = ExternalJarLoader.inspectDirectoryReadOnly(pluginsDir.resolve(dirId), CONTRACT);
				ManifestMetadata manifest = entry.getValue().manifest();
				snapshots.put(dirId, new StartupSnapshot(
						dirId, true, "failed", "FAILED",
						null, null, null,
						manifest == null ? null : manifest.id(),
						MarketPluginDirectory.firstNonBlank(
								manifest == null ? null : manifest.version(),
								inspection.implementationVersion()),
						entry.getValue().checksum(),
						inspection.jarName(), inspection.declaredApiVersion(), inspection.expectedApiVersion(),
						inspection.problem() == null ? "No adapter plugin provider declared in directory" : inspection.problem(),
						null, List.of()));
			}
		}
		return new LoadResult(List.copyOf(providers), List.copyOf(skipped), List.copyOf(loaders),
				List.copyOf(loadedPlugins), Map.copyOf(snapshots));
	}

	private static Map<String, StartupDiskMeta> snapshotStartupDirectories(Path pluginsDir) {
		Map<String, StartupDiskMeta> result = new TreeMap<>();
		List<Path> subdirectories;
		try {
			subdirectories = MarketPluginDirectory.listPluginSubdirectories(pluginsDir);
		} catch (UncheckedIOException e) {
			log.warn("[adapter-plugin] Cannot snapshot adapter plugins root '{}': {}", pluginsDir, e.getMessage());
			return result;
		}
		for (Path sub : subdirectories) {
			String id = sub.getFileName().toString();
			String checksum = null;
			try {
				checksum = MarketPluginDirectory.computePayloadChecksum(sub);
			} catch (IOException e) {
				log.warn("[adapter-plugin] Cannot compute startup checksum for directory '{}': {}", id, e.getMessage());
			}
			ManifestMetadata rawManifest = MarketPluginDirectory.readManifestMetadata(sub).orElse(null);
			ManifestMetadata manifest = rawManifest != null
					&& rawManifest.isValidMarketManifest(MarketPluginDirectory.marketKindFor(CONTRACT))
					? rawManifest : null;
			List<String> rawProvides = rawManifest == null ? List.of() : rawManifest.provides();
			String implVersion = null;
			if (!Files.isSymbolicLink(sub)) {
				DirectoryInspection inspection = ExternalJarLoader.inspectDirectoryReadOnly(sub, CONTRACT);
				implVersion = inspection.implementationVersion();
			}
			result.put(id, new StartupDiskMeta(checksum, manifest, rawProvides, implVersion));
		}
		return result;
	}

	/**
	 * Initializes any JDBC {@link Driver} implementations shipped inside the plugin's own directory so
	 * their standard static initializers register with {@link java.sql.DriverManager}. Because the
	 * adapter classes live in the same {@link URLClassLoader}, {@code DriverManager.getConnection(...)}
	 * invoked by the adapter authorizes these drivers naturally without a shim class while isolating
	 * them from other plugins.
	 */
	private static void initializeBundledJdbcDrivers(String dirName, URLClassLoader pluginClassLoader) {
		ServiceLoader<Driver> drivers = ServiceLoader.load(Driver.class, pluginClassLoader);
		var iterator = drivers.stream().iterator();
		while (true) {
			try {
				if (!iterator.hasNext()) {
					break;
				}
				ServiceLoader.Provider<Driver> driverProvider = iterator.next();
				Class<? extends Driver> driverClass = driverProvider.type();
				if (driverClass.getClassLoader() == pluginClassLoader) {
					driverProvider.get();
					log.debug("[adapter-plugin] Initialized JDBC driver {} for plugin '{}'",
							driverClass.getName(), dirName);
				}
			} catch (ServiceConfigurationError | LinkageError | RuntimeException e) {
				log.warn("[adapter-plugin] Ignoring JDBC driver service entry in plugin '{}': {}",
						dirName, e.getMessage());
			}
		}
	}

}
