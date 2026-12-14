package io.ontomato.dataengine.service.impl;

import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import org.springframework.stereotype.Service;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.util.FileUtil;

import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Service
public class LangServiceImpl implements LangService {

	private static final String DEFAULT_LANG = "en";
	private static final Set<String> TRADITIONAL_ZH_REGIONS = Set.of("TW", "HK", "MO");

	private Map<String, JSONArray> langMap = new HashMap<String, JSONArray>();

	/** Loads the Trigger shared copy bundle ({@code schedule-run-lang/<locale>.json}) flattened under {@code platformSchedules.*}. */
	public static Map<String, String> scheduleRunMessages(String locale) {
		var runTextFile = "schedule-run-lang/" + locale + ".json";
		if (LangServiceImpl.class.getClassLoader().getResource(runTextFile) == null) {
			return Map.of();
		}
		var runText = JSONObject.parseObject(FileUtil.getResourceFileLoadAll(runTextFile, "utf-8"));
		var messages = new LinkedHashMap<String, String>();
		runText.forEach((group, strings) -> ((JSONObject) strings).forEach((key, value) ->
				messages.put("platformSchedules." + group + "." + key, String.valueOf(value))));
		return messages;
	}

	@PostConstruct
	public void initService() {
		try {
			// Both file name and content are taken from the classpath: the same directory has only one way of being located, not dependent on the process working directory
			for (String langFileName : FileUtil.listResourceNames("lang")) {
				if (langFileName.endsWith(".json")) {
					String lang = langFileName.substring(0, langFileName.length() - 5);
					String content = FileUtil.getResourceFileLoadAll("lang/" + langFileName, "utf-8");
					JSONArray array = JSONArray.parseArray(content);
					scheduleRunMessages(lang).forEach((key, value) ->
							array.add(JSONObject.of("key", key, "value", value)));
					langMap.put(lang, array);
				}
			}
		} catch (Exception e) {
			log.error(e.getMessage(), e);
		}
	}

	@Override
	public java.util.Set<String> installedLanguages() {
		return java.util.Set.copyOf(langMap.keySet());
	}

	// The requested pack, then the installed English pack, then the key itself: an edition installs only
	// the packs it ships (open source: en only), so a request for another language must not fail.
	@Override
	public String get(String lang, String key) {
		String value = find(langMap.get(lang), key);
		if (value == null && lang != null && !lang.isBlank()) {
			String normalized = normalizeLanguageTag(lang);
			if (!normalized.equals(lang)) {
				value = find(langMap.get(normalized), key);
			}
			// A bare "zh" or unmapped Chinese region falls back to zh-CN when zh-TW is not installed.
			if (value == null && normalized.startsWith("zh") && !"zh-CN".equals(normalized)) {
				value = find(langMap.get("zh-CN"), key);
			}
		}
		if (value == null) {
			value = find(langMap.get(DEFAULT_LANG), key);
		}
		return value == null ? key : value;
	}

	private static String normalizeLanguageTag(String lang) {
		Locale parsed = Locale.forLanguageTag(lang.replace('_', '-'));
		String language = parsed.getLanguage();
		if ("zh".equals(language)) {
			boolean traditional = "Hant".equals(parsed.getScript())
					|| TRADITIONAL_ZH_REGIONS.contains(parsed.getCountry());
			return traditional ? "zh-TW" : "zh-CN";
		}
		return language.isEmpty() ? lang : language;
	}

	private static String find(JSONArray array, String key) {
		if (array == null) {
			return null;
		}
		for (int i = 0; i < array.size(); i++) {
			JSONObject obj = array.getJSONObject(i);
			if (obj.getString("key").equals(key)) {
				return obj.getString("value");
			}
		}
		return null;
	}

}
