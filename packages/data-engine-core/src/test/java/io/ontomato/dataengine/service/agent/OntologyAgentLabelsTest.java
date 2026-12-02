package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.LangService;
import org.junit.jupiter.api.Test;

class OntologyAgentLabelsTest {
  @Test void shippedMetadataUsesTheProviderLocaleWithoutChangingTheDefinition() {
    var language=mock(LangService.class);
    when(language.get("zh-CN","OntologyAgent.retrieval.name")).thenReturn("取数员");
    when(language.get("zh-CN","OntologyAgent.retrieval.description")).thenReturn("回答业务数据问题");
    var labels=new OntologyAgentLabels(language);
    var definition=JSONObject.of("id",OntologyAgentStore.RETRIEVER,"name","Data retrieval","description","Query");
    var translated=labels.localize(OntologyAgentStore.RETRIEVER,definition,"zh-CN");
    assertEquals("取数员",translated.getString("name"));assertEquals("回答业务数据问题",translated.getString("description"));
    assertEquals("Data retrieval",definition.getString("name"));
  }
  @Test void namesAuthoredInTheDomainAreNotTranslated() {
    var language=mock(LangService.class);var labels=new OntologyAgentLabels(language);
    var custom=JSONObject.of("id","56a15178-1111-4111-8111-111111111111","name","My governance","description","My scope");
    assertSame(custom,labels.localize(custom.getString("id"),custom,"zh-CN"));verifyNoInteractions(language);
  }
  @Test void useDeniedFormatsLocalizedAgentNameAndFallsBackToEnglish() {
    var language=mock(LangService.class);
    when(language.get("zh-CN","OntologyAgent.retrieval.name")).thenReturn("取数员");
    when(language.get("zh-CN","OntologyAgent.useDenied")).thenReturn("当前账号没有{agent}的使用权，请联系管理员");
    var labels=new OntologyAgentLabels(language);
    assertEquals("当前账号没有取数员的使用权，请联系管理员",labels.useDenied(OntologyAgentStore.RETRIEVER,"zh-CN"));
    assertEquals("The current account does not have permission to use Data retrieval. Please contact an administrator.",
        labels.useDenied(OntologyAgentStore.RETRIEVER,"en"));
  }
  @Test void localizedNameAndDescriptionTranslateBuiltinsAndFallBackToEnglishDefaults() {
    var language=mock(LangService.class);
    when(language.get("zh-CN","OntologyAgent.retrieval.name")).thenReturn("取数员");
    when(language.get("zh-CN","OntologyAgent.retrieval.description")).thenReturn("基于当前本体回答完整的数据问题");
    var labels=new OntologyAgentLabels(language);
    assertEquals("取数员",labels.localizedName(OntologyAgentStore.RETRIEVER,"zh-CN"));
    assertEquals("基于当前本体回答完整的数据问题",labels.localizedDescription(OntologyAgentStore.RETRIEVER,"zh-CN"));
    assertEquals("Data retrieval",labels.localizedName(OntologyAgentStore.RETRIEVER,"en"));
    assertEquals("Answer a data question using the ontology",labels.localizedDescription(OntologyAgentStore.RETRIEVER,"en"));
  }
}
