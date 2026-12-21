package io.ontomato.dataengine.config;

import io.ontomato.dataengine.filter.CorsFilter;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.beans.factory.annotation.Value;

@Configuration
public class WebConfiguration {
  @Bean
  public FilterRegistrationBean<CorsFilter> corsFilter(@Value("${ONTOMATO_CORS_ALLOWED_ORIGINS:}") String allowedOrigins) {
    var registration = new FilterRegistrationBean<CorsFilter>();
    registration.setFilter(new CorsFilter(allowedOrigins));
    registration.addUrlPatterns("/*");
    registration.setOrder(-1001);
    return registration;
  }
}
