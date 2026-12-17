package io.ontomato.dataengine.dao;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONReader;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.dataAdapter.ConnectionSecretCodec;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;

import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component("businessConfigDao")
public class BusinessConfigDao {

	@Autowired
	private JdbcTemplate jdbcTemplate;

	/** Optional in tests that construct the DAO directly; Spring injects it in the app. */
	@Autowired(required = false)
	private ConnectionSecretCodec connectionSecretCodec;

	static final String TABLE_NAME = "business_config";


	@PostConstruct
	public void initIndex() {
		jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS " + TABLE_NAME + " ("
				+ "id VARCHAR(64) PRIMARY KEY, "
				+ "content TEXT"
				+ ")");
		log.info(">>>businessConfig table initialization complete");
	}

	/**
	 * Save business configuration while preserving externally owned fields: pending legacy embedding
	 * data and Episteme's storage metadata block. Caller-supplied {@code episteme} values are never
	 * accepted here; only {@link #saveEpisteme} writes that block.
	 */
	public void save(BusinessConfig businessConfig, String domainId) {
		String stored = TABLE_NAME + ".content::jsonb";
		jdbcTemplate.update(
				"INSERT INTO " + TABLE_NAME + " (id, content) VALUES (?, ?) "
						+ "ON CONFLICT (id) DO UPDATE SET content = CASE WHEN jsonb_typeof(" + stored + ") = 'object' "
						+ "THEN (EXCLUDED.content::jsonb || jsonb_strip_nulls(jsonb_build_object("
						+ "'embeddingModelProperties', " + stored + " -> 'embeddingModelProperties', "
						+ "'embeddingVectorSource', " + stored + " -> 'embeddingVectorSource', "
						+ "'episteme', " + stored + " -> 'episteme')))::text "
						+ "ELSE EXCLUDED.content END",
				domainId, storedContent(businessConfig));
	}

	/** Persist only Episteme's managed storage block without touching other domain configuration. */
	public void saveEpisteme(BusinessConfig.EpistemeStorage episteme, String domainId) {
		String epistemeJson = JSON.toJSONString(episteme, Feature.WriteMapNullValue);
		int updated = jdbcTemplate.update(
				"UPDATE " + TABLE_NAME
						+ " SET content = (CASE WHEN jsonb_typeof(content::jsonb) = 'object' THEN content::jsonb ELSE '{}'::jsonb END"
						+ " || jsonb_build_object('episteme', ?::jsonb))::text WHERE id = ?",
				epistemeJson, domainId);
		if (updated == 0) {
			throw new IllegalStateException("Business configuration is not initialized for domain " + domainId);
		}
	}

	public void initialize(BusinessConfig businessConfig, String domainId) {
		jdbcTemplate.update(
				"INSERT INTO " + TABLE_NAME + " (id, content) VALUES (?, ?) ON CONFLICT (id) DO NOTHING",
				domainId, storedContent(businessConfig));
	}

	private String storedContent(BusinessConfig businessConfig) {
		JSONObject serialized = JSON.parseObject(JSON.toJSONString(businessConfig, Feature.WriteMapNullValue));
		serialized.remove("episteme");
		String content = JSON.toJSONString(serialized, Feature.WriteMapNullValue);
		return connectionSecretCodec == null ? content : connectionSecretCodec.encryptJson(content).json();
	}

	public BusinessConfig query(String domainId) {
		String content;
		try {
			content = jdbcTemplate.queryForObject(
					"SELECT content FROM " + TABLE_NAME + " WHERE id = ?",
					String.class, domainId);
		} catch (org.springframework.dao.EmptyResultDataAccessException e) {
			return null;
		}
		BusinessConfig businessConfig = JSON.parseObject(
				content, BusinessConfig.class, JSONReader.Feature.DisableReferenceDetect);
		if (businessConfig != null && connectionSecretCodec != null) {
			connectionSecretCodec.decryptInPlace(businessConfig);
		}
		return businessConfig;
	}

	/** Active datasource reference to a data adapter type (never exposes connection credentials). */
	public record AdapterTypeUsage(
			String domainId,
			String domainName,
			String mode,
			String sourceId,
			String sourceLabel,
			String adapterType) {}

	/**
	 * Scans all domains in {@code business_config} for active single-source or multi-source
	 * datasources using any of the given adapter types.
	 */
	public List<AdapterTypeUsage> findAdapterTypeUsages(Set<String> adapterTypes) {
		if (adapterTypes == null || adapterTypes.isEmpty()) {
			return List.of();
		}
		List<AdapterTypeUsage> usages = new ArrayList<>();
		jdbcTemplate.query(
				"SELECT bc.id, d.name AS domain_name, bc.content FROM " + TABLE_NAME
						+ " bc LEFT JOIN sys_domain d ON d.id = bc.id ORDER BY bc.id",
				rs -> {
					String domainId = rs.getString("id");
					String domainName = rs.getString("domain_name");
					String content = rs.getString("content");
					if (content == null || content.isBlank()) {
						return;
					}
					JSONObject config = JSON.parseObject(content);
					if (config == null) {
						return;
					}
					String activeAdapter = config.getString("dataAdapter");
					if ("multi".equals(activeAdapter)) {
						JSONObject multi = config.getJSONObject("multiDataSource");
						JSONArray sources = multi == null ? null : multi.getJSONArray("dataSources");
						if (sources != null) {
							for (int i = 0; i < sources.size(); i++) {
								JSONObject source = sources.getJSONObject(i);
								if (source == null) continue;
								String type = source.getString("adapterType");
								if (type != null && adapterTypes.contains(type)) {
									usages.add(new AdapterTypeUsage(
											domainId,
											domainName,
											"multi",
											source.getString("id"),
											source.getString("label"),
											type));
								}
							}
						}
					} else if (activeAdapter != null && adapterTypes.contains(activeAdapter)) {
						usages.add(new AdapterTypeUsage(domainId, domainName, "single", null, null, activeAdapter));
					}
				});
		return List.copyOf(usages);
	}

}
