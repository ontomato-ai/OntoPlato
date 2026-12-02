package io.ontomato.dataengine.config;

import java.util.ArrayList;
import java.util.List;

import org.springframework.boot.context.properties.ConfigurationProperties;

import lombok.Data;

@Data
@ConfigurationProperties(prefix = "ontomato.sso")
public class SSOProps {

//    /** URL of the endpoint that redirects to the login page */
    String authUrl = "/#/login";
    /** Login page URL */
    String loginPageUrl = "/#/login";
    /** Service home page URL */
    String homePageUrl = "/";
//    /** Single sign-out URL */
//    String sloUrl;
    /**
     * Login-free URLs, such as html, js, css, etc.
     */
    private List<String> permitAll = new ArrayList<>();

    /** API Key authentication switch */
    boolean apiKeyAuthEnabled = true;

    /** API Key request header name */
    String apiKeyHeaderName = "X-API-Key";

    /** API Key session timeout (seconds), 5 minutes by default */
    int apiKeySessionTimeout = 300;
}
