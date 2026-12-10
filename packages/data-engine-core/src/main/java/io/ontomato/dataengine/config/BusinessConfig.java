package io.ontomato.dataengine.config;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;


import lombok.Data;

@Data
public class BusinessConfig {

	/**
	 * Managed Episteme knowledge-base storage metadata for a domain.
	 *
	 * <p>Owned exclusively by {@code EpistemeSchema} and persisted only through
	 * {@code BusinessConfigService#setEpisteme}. Holds no database credentials: the platform
	 * PostgreSQL connection is resolved from {@code JdbcProps} at runtime.</p>
	 */
	@Data
	public static class EpistemeStorage {

		/** Dedicated PostgreSQL schema name ({@code episteme_<hash>}) for this domain. */
		private String schema;

		/** Additional non-{@code episteme_*} classes provisioned into this schema by approved schema proposals. */
		private List<String> managedClasses = new ArrayList<>();
	}

	
	private int knowledgeMaxResult;

    private Long dslCookerTimeout;

    private String lang;
    
    private String dataAdapter;
    /** Saved connection per data adapter type. */
    private Map<String, DataAdapterConnection> dataAdapterConnections = new LinkedHashMap<>();

    /**
     * Multi-source routing; {@code null} means a single-source domain.
     *
     * <p>Set together with {@code dataAdapter = "multi"}: the routing then decides which source each class
     * belongs to, and with the ontomap which source each relationship belongs to. See
     * {@link MultiDataSourceDefinition} for why it lives here rather than in the ontomap.</p>
     */
    private MultiDataSourceDefinition multiDataSource;

    /** Managed Episteme storage metadata; {@code null} when Episteme is not installed in this domain. */
    private EpistemeStorage episteme;

	public static BusinessConfig from(
			DataRagConfig dataRagConfig) {
		BusinessConfig businessConfig = new BusinessConfig();
			businessConfig.setKnowledgeMaxResult(dataRagConfig.getKnowledgeMaxResult());

			businessConfig.setDslCookerTimeout(dataRagConfig.getDslCookerTimeout());

			businessConfig.setDataAdapter(dataRagConfig.getDataAdapter());
		return businessConfig;
    }
}
