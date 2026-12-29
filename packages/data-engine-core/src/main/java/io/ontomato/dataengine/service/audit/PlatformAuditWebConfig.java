package io.ontomato.dataengine.service.audit;

import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@Configuration
@RequiredArgsConstructor
public class PlatformAuditWebConfig implements WebMvcConfigurer {
  private final PlatformAuditInterceptor platformAuditInterceptor;

  @Override
  public void addInterceptors(InterceptorRegistry registry) {
    registry.addInterceptor(platformAuditInterceptor).addPathPatterns("/**");
  }
}
