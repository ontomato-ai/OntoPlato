package io.ontomato.dataengine.dataAdapter;

import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.ServiceLoader;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Collectors;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.DiskSnapshot;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.util.DslUtil;
import jakarta.annotation.PreDestroy;

/**
 * The data adapters available to this engine, keyed by type.
 *
 * <p>Both built-in adapters and external adapter plugins are discovered through standard Java SPI
 * ({@code META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider}). The built-in
 * {@code multi} coordinator is always registered directly by the engine itself.</p>
 */
@Component
public class DataAdapterRegistry implements AutoCloseable {

	private final Map<String, DataAdapterProvider> providers = new HashMap<>();
	private final Set<String> builtInTypes;
	private final Set<String> pendingRemovedTypes = ConcurrentHashMap.newKeySet();
	private final Path pluginsDir;
	private final DataRagConfig dataRagConfig;
	private final JdbcProps platformDatabase;
	private final List<DataAdapterPluginLoader.SkippedPlugin> skippedPlugins;
	private final DataAdapterPluginLoader.LoadResult pluginLoadResult;

	@Autowired
	public DataAdapterRegistry(DataRagConfig dataRagConfig, JdbcProps platformDatabase) {
		this(dataRagConfig, DataAdapterPluginLoader.resolvePluginsDir(), platformDatabase);
	}

	/** Creates a registry discovering built-in adapters via SPI and external plugins with platform DB access. */
	public DataAdapterRegistry(DataRagConfig dataRagConfig, Path pluginsDir, JdbcProps platformDatabase) {
		this.dataRagConfig = dataRagConfig;
		this.pluginsDir = pluginsDir == null ? DataAdapterPluginLoader.resolvePluginsDir() : pluginsDir;
		this.platformDatabase = Objects.requireNonNull(platformDatabase, "platformDatabase is required");
		List<DataAdapterProvider> builtIn = new ArrayList<>();
		for (DataAdapterProvider provider : ServiceLoader.load(
				DataAdapterProvider.class, DataAdapterRegistry.class.getClassLoader())) {
			builtIn.add(provider);
		}
		builtIn.add(new MultiDataSourceAdapterProvider(this));
		registerAllStrict(builtIn);
		this.builtInTypes = Set.copyOf(this.providers.keySet());

		this.pluginLoadResult = DataAdapterPluginLoader.load(
				this.pluginsDir, this.builtInTypes, DataAdapterRegistry.class.getClassLoader());
		for (DataAdapterProvider external : this.pluginLoadResult.providers()) {
			this.providers.putIfAbsent(external.type(), external);
		}
		this.skippedPlugins = this.pluginLoadResult.skipped();
	}

	/** Explicit provider list constructor for unit tests that wire specific adapters directly. */
	public DataAdapterRegistry(List<DataAdapterProvider> providers, DataRagConfig dataRagConfig,
			JdbcProps platformDatabase) {
		this.dataRagConfig = dataRagConfig;
		this.pluginsDir = DataAdapterPluginLoader.resolvePluginsDir();
		this.platformDatabase = Objects.requireNonNull(platformDatabase, "platformDatabase is required");
		this.pluginLoadResult = DataAdapterPluginLoader.LoadResult.empty();
		this.skippedPlugins = List.of();
		registerAllStrict(providers);
		this.builtInTypes = Set.copyOf(this.providers.keySet());
	}

	private void registerAllStrict(List<DataAdapterProvider> list) {
		for (DataAdapterProvider provider : list) {
			if (this.providers.putIfAbsent(provider.type(), provider) != null) {
				throw new IllegalStateException("Duplicate data adapter type: " + provider.type());
			}
		}
	}

	public DataAdapterProvider provider(String type) {
		DataAdapterProvider provider = providers.get(type);
		if (provider == null) {
			throw new IllegalArgumentException(missingAdapterMessage(type));
		}
		return provider;
	}

	/**
	 * Resolves a provider for new datasource configuration writes, refusing types that have been
	 * removed or dropped by an upgrade and are awaiting a {@code data-engine} restart.
	 */
	public DataAdapterProvider requireConfigurableProvider(String type) {
		DataAdapterProvider provider = provider(type);
		if (isPendingRemoval(provider.type())) {
			throw new IllegalArgumentException(pendingRemovalMessage(provider.type()));
		}
		return provider;
	}

	public String pendingRemovalMessage(String type) {
		return "Data adapter '" + type
				+ "' is scheduled for removal and cannot be newly configured until data-engine restarts.";
	}

	private String missingAdapterMessage(String type) {
		String base = "Data adapter '" + type
				+ "' is not installed, or its plugin API version does not match this product (expected API v"
				+ DataAdapterPluginApi.VERSION + ").";
		if (skippedPlugins.isEmpty()) {
			return base;
		}
		String details = skippedPlugins.stream()
				.map(s -> s.pluginDir() + " (" + s.reason() + ")")
				.collect(Collectors.joining("; "));
		return base + " Skipped plugins at startup: " + details;
	}

	public boolean isInstalled(String type) {
		return providers.containsKey(type);
	}

	public boolean isPendingRemoval(String type) {
		return type != null && pendingRemovedTypes.contains(type);
	}

	public boolean isAvailableForConfiguration(String type) {
		return isInstalled(type) && !isPendingRemoval(type);
	}

	/** Marks adapter types removed by uninstall/upgrade so new datasource writes are refused prior to restart. */
	public void markTypesPendingRemoval(Collection<String> types) {
		if (types == null) {
			return;
		}
		for (String type : types) {
			if (type != null && !type.isBlank() && !builtInTypes.contains(type)) {
				pendingRemovedTypes.add(type);
			}
		}
	}

	/** Clears the pending-removal guard (for rollback or when a removed type is re-installed before restart). */
	public void unmarkTypesPendingRemoval(Collection<String> types) {
		if (types == null) {
			return;
		}
		for (String type : types) {
			if (type != null) {
				pendingRemovedTypes.remove(type);
			}
		}
	}

	/** External plugin directories skipped during startup due to version mismatch or load errors. */
	public List<DataAdapterPluginLoader.SkippedPlugin> skippedPlugins() {
		return skippedPlugins;
	}

	public Path pluginsDir() {
		return pluginsDir;
	}

	public Set<String> builtInTypes() {
		return builtInTypes;
	}

	public List<DataAdapterPluginLoader.LoadedPlugin> loadedPlugins() {
		return pluginLoadResult.loadedPlugins();
	}

	public PluginRuntimeStatus runtimeStatus(String pluginDir) {
		Path target = MarketPluginDirectory.isValidDataAdapterDirName(pluginDir) ? pluginsDir.resolve(pluginDir) : null;
		DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(target, DataAdapterPluginLoader.CONTRACT);
		return MarketPluginDirectory.buildRuntimeStatus(
				"data-adapter",
				pluginDir,
				pluginLoadResult.startupSnapshots().get(pluginDir),
				disk,
				DataAdapterPluginApi.VERSION);
	}

	/** Computes two-column startup vs live-disk runtime truth for all known external data adapter directories. */
	public List<PluginRuntimeStatus> runtimeStatuses() {
		TreeSet<String> dirs = new TreeSet<>(pluginLoadResult.startupSnapshots().keySet());
		for (Path sub : MarketPluginDirectory.listPluginSubdirectories(pluginsDir)) {
			dirs.add(sub.getFileName().toString());
		}
		List<PluginRuntimeStatus> result = new ArrayList<>(dirs.size());
		for (String dir : dirs) {
			DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(pluginsDir.resolve(dir), DataAdapterPluginLoader.CONTRACT);
			result.add(MarketPluginDirectory.buildRuntimeStatus(
					"data-adapter",
					dir,
					pluginLoadResult.startupSnapshots().get(dir),
					disk,
					DataAdapterPluginApi.VERSION));
		}
		return List.copyOf(result);
	}

	/**
	 * The adapter of the business config's current type, with Episteme routing layered when installed.
	 * The single exit through which an ontomap reaches adapters: it is handed over as {@link DslUtil#adapterView}.
	 */
	public DataAdapter create(BusinessConfig businessConfig, Map<String, Object> storedJsonRule) {
		Map<String, Object> jsonRule = DslUtil.adapterView(storedJsonRule);
		if (businessConfig.getEpisteme() != null) {
			return new EpistemeRoutingAdapter(this, businessConfig, dataRagConfig, platformDatabase, jsonRule);
		}
		String type = businessConfig.getDataAdapter();
		// The provider reads the whole config, so a type that needs more than one connection can build itself;
		// the default implementation falls back to the connection saved under its own type, which keeps the
		// historical single-connection shape: a type never configured has no connection, and only a query
		// actually needs values.
		return provider(type).create(businessConfig, dataRagConfig, jsonRule);
	}

	/** An adapter for a candidate connection, leaving the saved configuration untouched. */
	public DataAdapter createForTest(String type, DataAdapterConnection connection) {
		return provider(type).create(connection, dataRagConfig, null);
	}

	public boolean supportsSandbox(BusinessConfig config) {
		return create(config, null).supportsSandbox();
	}

	public List<DataAdapterProvider> installed() {
		return providers.values().stream().sorted(Comparator.comparing(DataAdapterProvider::label)).toList();
	}

	@Override
	@PreDestroy
	public void close() {
		pluginLoadResult.close();
	}
}
