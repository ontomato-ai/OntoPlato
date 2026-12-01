package io.ontomato.dataengine.service.sys.bean;

/** One account to create or update in the current domain: null keeps the stored profile value. */
public record UserBatchItem(String loginCode, String userName, String mobileNumber, String email,
        String imsAdress, String notes) {}
