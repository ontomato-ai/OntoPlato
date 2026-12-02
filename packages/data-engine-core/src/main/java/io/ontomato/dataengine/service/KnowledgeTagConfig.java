package io.ontomato.dataengine.service;

import org.springframework.stereotype.Service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.util.FileUtil;

/**
 * The business knowledge tag candidates. The values are data, not interface copy: they come from the shipped
 * non-language configuration file, so the same stored value is used whichever language the caller asks for.
 * Language packs only name the candidates.
 */
@Service
public class KnowledgeTagConfig {

    private final JSONObject values;

    public KnowledgeTagConfig() {
        this(JSON.parseObject(FileUtil.getResourceFileLoadAll("business-knowledge.json", "utf-8")));
    }

    public KnowledgeTagConfig(JSONObject values) {
        this.values = values;
    }

    /** The stored value of one candidate, keyed general/business/tech. */
    public String value(String key) {
        return values.getString(key);
    }
}
