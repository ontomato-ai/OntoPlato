package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.PresetAgentCatalog;
import io.ontomato.dataengine.service.LangService;
import org.junit.jupiter.api.Test;

class OntologyAgentLabelsTest {
  private static PresetAgentCatalog catalog() throws Exception {
    return new PresetAgentCatalog(new ObjectMapper());
  }

  @Test void shippedMetadataUsesTheProviderLocaleWithoutChangingTheDefinition() throws Exception {
    var language=mock(LangService.class);
    when(language.get("zh-CN","OntologyAgent.retrieval.name")).thenReturn("取数员");
    when(language.get("zh-CN","OntologyAgent.retrieval.description")).thenReturn("回答业务数据问题");
    var labels=new OntologyAgentLabels(language, catalog());
    var definition=JSONObject.of("id",OntologyAgentStore.RETRIEVER,"name","Data retrieval",
        "description","Answer a data question using the ontology");
    var translated=labels.localize(OntologyAgentStore.RETRIEVER,definition,"zh-CN");
    assertEquals("取数员",translated.getString("name"));assertEquals("回答业务数据问题",translated.getString("description"));
    assertEquals("Data retrieval",definition.getString("name"));
  }
  @Test void clearedDescriptionAndCustomNameOnRetrieverArePreservedVerbatim() throws Exception {
    var language=mock(LangService.class);
    when(language.get("zh-CN","OntologyAgent.retrieval.name")).thenReturn("取数员");
    when(language.get("zh-CN","OntologyAgent.retrieval.description")).thenReturn("回答业务数据问题");
    var labels=new OntologyAgentLabels(language, catalog());
    var edited=JSONObject.of("id",OntologyAgentStore.RETRIEVER,"name","Sales Retriever","description","");
    var localized=labels.localize(OntologyAgentStore.RETRIEVER,edited,"zh-CN");
    assertEquals("Sales Retriever",localized.getString("name"));
    assertEquals("",localized.getString("description"));
  }
  @Test void namesAuthoredInTheDomainAreNotTranslated() throws Exception {
    var language=mock(LangService.class);var labels=new OntologyAgentLabels(language, catalog());
    var custom=JSONObject.of("id","56a15178-1111-4111-8111-111111111111","name","My governance","description","My scope");
    assertSame(custom,labels.localize(custom.getString("id"),custom,"zh-CN"));verifyNoInteractions(language);
  }
  @Test void useDeniedFormatsLocalizedAgentNameAndFallsBackToEnglish() throws Exception {
    var language=mock(LangService.class);
    when(language.get("zh-CN","OntologyAgent.retrieval.name")).thenReturn("取数员");
    when(language.get("zh-CN","OntologyAgent.useDenied")).thenReturn("当前账号没有{agent}的使用权，请联系管理员");
    var labels=new OntologyAgentLabels(language, catalog());
    assertEquals("当前账号没有取数员的使用权，请联系管理员",labels.useDenied(OntologyAgentStore.RETRIEVER,"zh-CN"));
    assertEquals("The current account does not have permission to use Data retrieval. Please contact an administrator.",
        labels.useDenied(OntologyAgentStore.RETRIEVER,"en"));
  }
  @Test void localizedNameAndDescriptionTranslateBuiltinsAndFallBackToEnglishDefaults() throws Exception {
    var language=mock(LangService.class);
    when(language.get("zh-CN","OntologyAgent.retrieval.name")).thenReturn("取数员");
    when(language.get("zh-CN","OntologyAgent.retrieval.description")).thenReturn("基于当前本体回答完整的数据问题");
    var labels=new OntologyAgentLabels(language, catalog());
    assertEquals("取数员",labels.localizedName(OntologyAgentStore.RETRIEVER,"zh-CN"));
    assertEquals("基于当前本体回答完整的数据问题",labels.localizedDescription(OntologyAgentStore.RETRIEVER,"zh-CN"));
    assertEquals("Data retrieval",labels.localizedName(OntologyAgentStore.RETRIEVER,"en"));
    assertEquals("Answer a data question using the ontology",labels.localizedDescription(OntologyAgentStore.RETRIEVER,"en"));
  }
}
