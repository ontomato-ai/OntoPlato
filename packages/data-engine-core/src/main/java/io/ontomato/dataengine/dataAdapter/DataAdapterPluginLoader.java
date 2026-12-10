package io.ontomato.dataengine.dataAdapter;

import java.io.Closeable;
import java.net.URLClassLoader;
import java.nio.file.Path;
import java.sql.Driver;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.ServiceConfigurationError;
import java.util.ServiceLoader;
import java.util.Set;

import io.ontomato.dataengine.plugins.ExternalJarLoader;
import lombok.extern.slf4j.Slf4j;

/**
 * Discovers and loads external data adapter plugins from {@code backend_data/adapters/<name>/}.
 *
 * <p>Each immediate subdirectory under the plugins root holds one plugin jar together with its own
 * JDBC driver and private dependencies, and receives its own isolated {@link URLClassLoader}. Every
 * plugin jar is inspected at the ZIP/manifest level before any bytecode is loaded so an incompatible
 * or malformed plugin is reported clearly and skipped without breaking engine startup.</p>
 */
@Slf4j
public final class DataAdapterPluginLoader {

	public record SkippedPlugin(
			String pluginDir,
			String jarName,
			String declaredApiVersion,
			int expectedApiVersion,
			String reason) {
	}

	public record LoadResult(
			List<DataAdapterProvider> providers,
			List<SkippedPlugin> skipped,
			List<URLClassLoader> classLoaders) implements Closeable {

		public static LoadResult empty() {
			return new LoadResult(List.of(), List.of(), List.of());
		}

		@Override
		public void close() {
			for (URLClassLoader loader : classLoaders) {
				ExternalJarLoader.close(loader);
			}
		}
	}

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
        var contract = new ExternalJarLoader.Contract("adapter", DataAdapterPluginApi.VERSION,
                DataAdapterPluginApi.MANIFEST_HEADER, DataAdapterProvider.class);
        var discovery = ExternalJarLoader.discover(pluginsDir, contract, parentClassLoader, packageName -> true);
        List<SkippedPlugin> skipped = new ArrayList<>();
        for (var failure : discovery.skipped()) {
            skipped.add(new SkippedPlugin(failure.pluginDir(), failure.jarName(), failure.declaredApiVersion(),
                    failure.expectedApiVersion(), failure.reason()));
        }
        Set<String> claimedTypes = new HashSet<>(alreadyInstalledTypes);
        List<DataAdapterProvider> providers = new ArrayList<>();
        List<URLClassLoader> loaders = new ArrayList<>();
        for (var directory : discovery.directories()) {
            Map<String, DataAdapterProvider> local = new LinkedHashMap<>();
            try {
                initializeBundledJdbcDrivers(directory.id(), directory.loader());
                for (String className : directory.providerClasses()) {
                    DataAdapterProvider provider = directory.instantiate(className, DataAdapterProvider.class);
                    String type = provider.type();
                    if (type == null || type.isBlank()) {
                        throw new IllegalStateException("Provider " + className + " returned blank adapter type");
                    }
                    if (claimedTypes.contains(type) || local.putIfAbsent(type, provider) != null) {
                        throw new IllegalStateException("Duplicate data adapter type '" + type
                                + "' conflicts with an already installed adapter");
                    }
                }
            } catch (Throwable failure) {
                ExternalJarLoader.close(directory.loader());
                String reason = failure.getClass().getSimpleName() + ": " + failure.getMessage();
                skipped.add(new SkippedPlugin(directory.id(), directory.jarName(),
                        String.valueOf(contract.version()), contract.version(), reason));
                log.error("[adapter-plugin] Failed to load plugin directory '{}': {}", directory.id(), reason, failure);
                continue;
            }
            claimedTypes.addAll(local.keySet());
            providers.addAll(local.values());
            loaders.add(directory.loader());
            log.info("[adapter-plugin] Loaded external adapter plugin '{}' (API v{}, types={})",
                    directory.id(), contract.version(), local.keySet());
        }
        return new LoadResult(List.copyOf(providers), List.copyOf(skipped), List.copyOf(loaders));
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
