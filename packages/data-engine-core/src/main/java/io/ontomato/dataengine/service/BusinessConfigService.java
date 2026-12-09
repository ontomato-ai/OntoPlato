package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;

public interface BusinessConfigService {

	/** Save domain business configuration (never modifies the Episteme storage metadata block). */
	public void set(BusinessConfig businessConfig, String domainId);

	/** Save Episteme's domain storage metadata block; called exclusively by EpistemeSchema. */
	public void setEpisteme(BusinessConfig.EpistemeStorage episteme, String domainId);

	void initializeBusinessConfig(String domainId);

	public BusinessConfig get(String domainId);
	
	public JSONObject getRuntimeWholeConfig(String domainId);

	/** The diagnosis view of the running configuration: named non-secret fields only, never keys, passwords or raw headers. */
	public JSONObject getDiagnosticConfig(String domainId);
	
	public String getWholeConfigDesc();
	
}
