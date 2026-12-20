package io.ontomato.dataengine.core.bean;

public interface User {

    String getId();

    String getLoginCode();

    String getUserName();

    boolean isEnable();
    
    String getDomainId();

    @com.fasterxml.jackson.annotation.JsonIgnore
    default String getMembershipId() { return null; }

    @com.fasterxml.jackson.annotation.JsonIgnore
    default Long getMembershipSeq() { return null; }
}
