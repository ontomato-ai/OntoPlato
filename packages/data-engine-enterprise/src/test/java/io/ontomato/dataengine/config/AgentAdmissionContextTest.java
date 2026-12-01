package io.ontomato.dataengine.config;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.mockito.Mockito.mock;

import io.ontomato.dataengine.service.DataSandboxService;
import io.ontomato.dataengine.service.agent.AgentCaller;
import io.ontomato.dataengine.service.agent.AgentChannelRuns;
import io.ontomato.dataengine.service.agent.OntologyGenerationService;
import io.ontomato.dataengine.service.impl.AdminServiceImpl;
import io.ontomato.dataengine.service.impl.KnowledgeServiceImpl;
import io.ontomato.dataengine.service.sys.impl.EnterpriseScheduleIdentity;
import io.ontomato.dataengine.service.sys.impl.MemberIdentitySnapshotLookup;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectAttributeLookup;
import io.ontomato.dataengine.service.sys.impl.ParameterizedRowPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.UserPermissionSvcImpl;
import java.beans.Introspector;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

/** Real beans on the smoke-test cycle; only external ports and lower-level persistence are substitutes. */
class AgentAdmissionContextTest {
  private static final List<Class<?>> BEANS=List.of(DataSandboxService.class,
      SaTokenIdentityService.class,UserPermissionSvcImpl.class,ParameterizedRowPermissionSvc.class,
      AdminServiceImpl.class,KnowledgeServiceImpl.class,OntologyGenerationService.class,
      AgentCaller.class,AgentChannelRuns.class,EnterpriseScheduleIdentity.class,
      MemberIdentitySnapshotLookup.class,MemberSubjectAttributeLookup.class,
      io.ontomato.dataengine.service.agent.AgentExecutionAccess.class,
      io.ontomato.dataengine.service.identity.UserCredentials.class,
      io.ontomato.dataengine.service.QueryGrantService.class,
      io.ontomato.dataengine.service.QueryAccessService.class,
      io.ontomato.dataengine.service.agent.OntologyAgentAccess.class,
      io.ontomato.dataengine.service.agent.AgentExecutionScope.class,
      io.ontomato.dataengine.controller.QueryGrantFilter.class,
      io.ontomato.dataengine.service.agent.GenerationOperations.class);

  @Test void eagerlyCreatesEnterpriseAdmissionWithoutCircularReferences() {
    try(var context=new AnnotationConfigApplicationContext()) {
      context.setAllowCircularReferences(false);
      context.getBeanFactory().registerSingleton("jdbcInitDb",new Object());
      Set<Class<?>> dependencies=new LinkedHashSet<>();
      for(Class<?> type:BEANS) {
        context.registerBean(Introspector.decapitalize(type.getSimpleName()),type);
        for(var constructor:type.getDeclaredConstructors()) for(var parameter:constructor.getParameters())
          if(!parameter.isAnnotationPresent(Value.class)) dependencies.add(parameter.getType());
        for(var field:type.getDeclaredFields())
          if(field.isAnnotationPresent(Autowired.class)) dependencies.add(field.getType());
      }
      for(Class<?> dependency:dependencies)
        if(!ObjectProvider.class.isAssignableFrom(dependency) && BEANS.stream().noneMatch(dependency::isAssignableFrom))
          registerPort(context,dependency);
      context.refresh();
      for(Class<?> type:BEANS) assertNotNull(context.getBean(type));
    }
  }

  private static <T> void registerPort(AnnotationConfigApplicationContext context,Class<T> type) {
    context.getBeanFactory().registerSingleton(Introspector.decapitalize(type.getSimpleName()),mock(type));
  }
}
