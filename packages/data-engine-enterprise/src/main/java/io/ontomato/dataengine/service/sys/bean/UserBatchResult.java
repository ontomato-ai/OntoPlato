package io.ontomato.dataengine.service.sys.bean;

/** Per-account outcome of a user batch: created is true for a new account, joined is true when membership was added. */
public record UserBatchResult(String loginCode, String userId, boolean created, boolean joined) {}
