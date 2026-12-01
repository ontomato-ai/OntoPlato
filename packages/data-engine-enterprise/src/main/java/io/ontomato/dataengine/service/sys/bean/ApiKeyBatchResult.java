package io.ontomato.dataengine.service.sys.bean;

/** Per-member outcome of an API Key batch: apiKey carries plaintext only when issued, null when skipped. */
public record ApiKeyBatchResult(String userId, String loginCode, boolean issued, String apiKey) {}
