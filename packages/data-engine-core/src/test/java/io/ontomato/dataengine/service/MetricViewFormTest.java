package io.ontomato.dataengine.service;

import static io.ontomato.dataengine.service.authorization.CapabilityDefinitionTestSupport.allowedDefinitions;
import static io.ontomato.dataengine.service.authorization.CapabilityDefinitionTestSupport.subject;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.metricView.MetricViewBinding;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.ObjectPolicyCandidate;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.service.impl.MetricViewServiceImpl;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/** The MetricView owner describes the panel's fields, values, controls, read-only rules and save shape. */
class MetricViewFormTest {
  private final MetricViewServiceImpl service = new MetricViewServiceImpl();
  private final MetricViewDao metricViewDao = mock(MetricViewDao.class);
  private final FunctionDao functionDao = mock(FunctionDao.class);
  private final LangService langService = mock(LangService.class);
  private final AuthorizationPolicies firstPublication = mock(AuthorizationPolicies.class);

  @BeforeEach
  void setup() {
    ReflectionTestUtils.setField(service, "definitions", allowedDefinitions("domain-a", "user-1"));
    ReflectionTestUtils.setField(service, "firstPublication", firstPublication);
    ReflectionTestUtils.setField(service, "metricViewDao", metricViewDao);
    ReflectionTestUtils.setField(service, "functionDao", functionDao);
    ReflectionTestUtils.setField(service, "langService", langService);
    when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));
    when(firstPublication.objectPolicyCandidates("domain-a")).thenReturn(List.of());
    stubFirstPublicationOptions(true, List.of());
  }

  private void stubFirstPublicationOptions(boolean canSelectPolicy, List<ObjectPolicyCandidate> candidates) {
    when(firstPublication.objectPolicyCandidates("domain-a")).thenReturn(candidates);
    var opts = new ArrayList<AuthorizationPolicies.FirstPublicationOption>();
    opts.add(new AuthorizationPolicies.FirstPublicationOption(AuthorizationPolicies.Audience.self, "Only me", "Only me desc", false, null));
    opts.add(new AuthorizationPolicies.FirstPublicationOption(AuthorizationPolicies.Audience.domain, "Everyone in domain", "Domain desc", false, null));
    if (canSelectPolicy) {
      boolean noPolicies = candidates.isEmpty();
      opts.add(new AuthorizationPolicies.FirstPublicationOption(
          AuthorizationPolicies.Audience.policy, "Specific policy", "Policy desc", noPolicies,
          noPolicies ? "No object policies available in this domain" : null));
    }
    when(firstPublication.firstPublicationOptions(any(), any())).thenReturn(
        new AuthorizationPolicies.FirstPublicationOptions(
            AuthorizationPolicies.Audience.self, "Access scope", "Help", "Policy",
            "No object policies available in this domain", canSelectPolicy, List.copyOf(opts), candidates));
  }

  @Test
  void describesAnExistingMetricWithItsControlsAndSaveShape() {
    MetricView metric = metric();
    stubMetric(metric);

    JSONObject form = form(objectTarget("m1"));

    assertEquals("Revenue", form.getJSONObject("values").getString("name"));
    assertEquals(List.of(), errorsOf(form));
    JSONObject name = field(form, "/name");
    assertEquals("text", name.getJSONObject("control").getString("kind"));
    assertTrue(name.getBooleanValue("required"));
    assertFalse(name.getBooleanValue("readOnly"));
    JSONObject status = field(form, "/status");
    assertEquals("select", status.getJSONObject("control").getString("kind"));
    assertEquals(List.of("PENDING_REVIEW", "PUBLISHED", "UNUSED"),
        status.getJSONObject("control").getJSONArray("options").stream().map(option -> ((JSONObject) option).getString("value")).toList());
    assertEquals("string-array", field(form, "/matchQuestions").getJSONObject("control").getString("kind"));
    JSONObject files = field(form, "/function/files");
    assertEquals("code-files", files.getJSONObject("control").getString("kind"));
    assertTrue(files.getBooleanValue("required"));
    JSONObject parameters = field(form, "/function/parameters");
    assertEquals("object-array", parameters.getJSONObject("control").getString("kind"));
    assertTrue(parameters.getBooleanValue("refreshOnChange"));
    JSONArray parameterTypeOptions = field(parameters.getJSONObject("control").getJSONArray("itemFields"), "/type")
        .getJSONObject("control").getJSONArray("options");
    assertEquals(
        List.of(
            Parameter.TYPE_STRING,
            Parameter.TYPE_NUMBER,
            Parameter.TYPE_TIME,
            Parameter.TYPE_STRING_ARRAY,
            Parameter.TYPE_NUMBER_ARRAY,
            Parameter.TYPE_TIME_ARRAY,
            Parameter.TYPE_ONTOOBJ,
            Parameter.TYPE_DATASET),
        parameterTypeOptions.stream().map(opt -> ((JSONObject) opt).getString("value")).toList());
    assertEquals(
        List.of(
            "PanelForm.parameter.type.string",
            "PanelForm.parameter.type.number",
            "PanelForm.parameter.type.time",
            "PanelForm.parameter.type.stringArray",
            "PanelForm.parameter.type.numberArray",
            "PanelForm.parameter.type.timeArray",
            "PanelForm.parameter.type.object",
            "PanelForm.parameter.type.objectArray"),
        parameterTypeOptions.stream().map(opt -> ((JSONObject) opt).getString("label")).toList());
    assertEquals("code", field(form, "/function/returnDef/columnLabels").getJSONObject("control").getString("kind"));

    JSONObject bindings = field(form, "/bindings");
    // The page said what a binding shares with its metric and how its values are written.
    assertEquals("PanelForm.metricBindingsHelp", bindings.getString("help"));
    JSONObject control = bindings.getJSONObject("control");
    assertEquals("object-array", control.getString("kind"));
    assertEquals("/id", control.getString("itemKeyPath"));
    assertEquals("hidden", field(control.getJSONArray("itemFields"), "/id").getJSONObject("control").getString("kind"));
    assertEquals("string-array", field(control.getJSONArray("itemFields"), "/matchQuestions").getJSONObject("control").getString("kind"));
    JSONObject amount = field(control.getJSONArray("itemFields"), "/parameters/amount");
    assertEquals("code", amount.getJSONObject("control").getString("kind"));
    assertEquals("json", amount.getJSONObject("control").getString("language"));
    assertEquals(List.of("number", "null"), amount.getJSONObject("valueSchema").getJSONArray("type").toJavaList(String.class));
    JSONObject labels = field(control.getJSONArray("itemFields"), "/parameters/labels");
    assertEquals(List.of("array", "null"), labels.getJSONObject("valueSchema").getJSONArray("type").toJavaList(String.class));
    assertEquals("string", labels.getJSONObject("valueSchema").getJSONObject("items").getString("type"));
    JSONObject defaultItem = control.getJSONObject("defaultItem");
    assertEquals("", defaultItem.getString("name"));
    assertTrue(defaultItem.getJSONArray("matchQuestions").isEmpty());
    assertTrue(defaultItem.getJSONObject("parameters").containsKey("amount"));
    assertNull(defaultItem.getJSONObject("parameters").get("amount"));

    JSONObject save = form.getJSONObject("save");
    assertEquals("POST", save.getString("method"));
    assertEquals("/metricView/save", save.getString("path"));
    assertEquals("object", save.getJSONObject("bodySchema").getString("type"));
    assertFalse(save.getJSONObject("bodySchema").getJSONObject("properties").containsKey("interfaceMethod"));
    assertFalse(form.containsKey("revision"));
  }

  @Test
  void aSystemMetricIsReadOnlyEverywhere() {
    MetricView metric = metric();
    metric.setOrigin(MetricView.ORIGIN_SYSTEM);
    stubMetric(metric);

    JSONObject form = form(objectTarget("m1"));

    for (Object item : form.getJSONArray("fields"))
      assertTrue(((JSONObject) item).getBooleanValue("readOnly"), ((JSONObject) item).getString("path"));
    assertEquals("MetricView.cannotModifySystem", field(form, "/name").getString("readOnlyReason"));
  }

  @Test
  void aWorkflowPendingMetricSaysToEditTheWorkflow() {
    MetricView metric = metric();
    metric.setWorkflowSource(new MetricView.WorkflowSource("w1", 1, MetricView.WorkflowSource.Purpose.pending));
    stubMetric(metric);

    JSONObject form = form(objectTarget("m1"));

    assertEquals("PanelForm.readOnly.workflowPending", field(form, "/bindings").getString("readOnlyReason"));
  }

  @Test
  void refreshingParametersRebuildsTheBindingParameterFields() {
    MetricView metric = metric();
    stubMetric(metric);
    JSONObject values = asset(metric);
    JSONObject function = values.getJSONObject("function");
    JSONArray defs = function.getJSONArray("parameters");
    defs.add(JSONObject.of("name", "region", "type", Parameter.TYPE_STRING, "description", "Region area"));
    JSONObject request = objectTarget("m1");
    request.put("values", values);
    request.put("changedField", "/function/parameters");

    JSONObject form = service.form(request, "en", subject("domain-a", "user-1"));

    assertCarries(values, form.getJSONObject("values"));
    assertEquals(List.of(), errorsOf(form));
    JSONObject bindings = field(form, "/bindings").getJSONObject("control");
    JSONObject region = field(bindings.getJSONArray("itemFields"), "/parameters/region");
    assertEquals("Region area", region.getString("help"));
    assertEquals(List.of("string", "null"), region.getJSONObject("valueSchema").getJSONArray("type").toJavaList(String.class));
    assertTrue(bindings.getJSONObject("defaultItem").getJSONObject("parameters").containsKey("region"));
  }

  @Test
  void anObjectTargetOutsideThisDomainIsRefusedAsNotFound() {
    OwnerRefusal refusal = assertThrows(OwnerRefusal.class, () -> form(objectTarget("missing")));

    assertEquals("METRIC_VIEW_NOT_FOUND", refusal.code());
    assertEquals("MetricView.notFound", refusal.getMessage());
  }

  @Test
  void aDraftGetsThePageDefaultsAndCreateOperation() {
    JSONObject form = form(JSONObject.of("target", JSONObject.of("kind", "draft")));

    JSONObject values = form.getJSONObject("values");
    assertFalse(values.containsKey("id"));
    assertEquals("PENDING_REVIEW", values.getString("status"));
    assertEquals("USER", values.getString("origin"));
    assertEquals("OPERATION_READ", values.getJSONObject("function").getString("operation"));
    // A new metric's query starts from no column labels, as the page always showed it.
    assertEquals(new JSONObject(), values.getJSONObject("function").getJSONObject("returnDef").getJSONObject("columnLabels"));
    assertTrue(values.getJSONArray("bindings").isEmpty());
    assertEquals("string-array", field(form, "/matchQuestions").getJSONObject("control").getString("kind"));
    assertEquals("object-array", field(form, "/bindings").getJSONObject("control").getString("kind"));
  }

  @Test
  void anIncomingDraftIsCheckedWithoutSaving() {
    JSONObject values = MetricViewForm.defaults();
    values.put("name", "New metric");
    JSONObject request = JSONObject.of("target", JSONObject.of("kind", "draft"));
    request.put("values", values);
    request.put("changedField", null);

    JSONObject form = service.form(request, "en", subject("domain-a", "user-1"));

    verify(metricViewDao, never()).save(any());
    assertEquals("New metric", form.getJSONObject("values").getString("name"));
    assertEquals(List.of(), errorsOf(form));
  }

  @Test
  void aDraftThatGivesOnlySomeFieldsKeepsTheMetricsOtherValues() {
    MetricView metric = metric();
    stubMetric(metric);
    JSONObject request = objectTarget("m1");
    request.put("values", JSONObject.of("description", "Weekly revenue", "function", JSONObject.of("logic", "Count orders")));
    request.put("changedField", null);

    JSONObject form = service.form(request, "en", subject("domain-a", "user-1"));

    JSONObject values = form.getJSONObject("values");
    assertEquals(List.of(), errorsOf(form));
    assertEquals("Revenue", values.getString("name"));
    assertEquals("Weekly revenue", values.getString("description"));
    assertEquals("Count orders", values.getJSONObject("function").getString("logic"));
    assertEquals("Revenue function", values.getJSONObject("function").getString("name"));
    assertNotNull(values.getJSONObject("function").getJSONArray("files"));
    assertEquals(1, values.getJSONArray("bindings").size());
  }

  @Test
  void aMalformedDraftIsStillDescribedWithItsErrors() {
    JSONObject values = MetricViewForm.defaults();
    values.put("name", "New metric");
    values.put("function", "not an object");

    JSONObject form = draft(values);

    assertError(errorsOf(form), "/function", "invalid_object");
    assertCarries(values, form.getJSONObject("values"));
    assertTrue(field(form, "/bindings").getJSONObject("control").getJSONObject("defaultItem").getJSONObject("parameters").isEmpty());

    values = MetricViewForm.defaults();
    values.put("name", "New metric");
    values.getJSONObject("function").put("parameters",
        JSONArray.of("not a definition", JSONObject.of("name", "amount", "type", Parameter.TYPE_NUMBER)));
    form = draft(values);
    JSONObject defaultItem = field(form, "/bindings").getJSONObject("control").getJSONObject("defaultItem");
    assertEquals(Set.of("amount"), defaultItem.getJSONObject("parameters").keySet());

    values.getJSONObject("function").put("parameters", "not an array");
    form = draft(values);
    assertTrue(field(form, "/bindings").getJSONObject("control").getJSONObject("defaultItem").getJSONObject("parameters").isEmpty());
  }

  @Test
  void rejectsADraftAtTheFieldThatFails() {
    JSONObject values = MetricViewForm.defaults();
    values.put("name", "New metric");
    values.getJSONObject("function").getJSONObject("returnDef").put("columnLabels", "not an object");
    assertError(draftErrors(values), "/function/returnDef/columnLabels", "invalid_object");

    values = MetricViewForm.defaults();
    values.put("name", "New metric");
    values.getJSONObject("function").put("files", new JSONArray());
    assertError(draftErrors(values), "/function/files", "invalid_object");

    values = MetricViewForm.defaults();
    values.put("name", "New metric");
    values.put("matchQuestions", "one question");
    assertError(draftErrors(values), "/matchQuestions", "invalid_array");

    values = MetricViewForm.defaults();
    values.put("name", "");
    assertError(draftErrors(values), "/name", "required");

    values = MetricViewForm.defaults();
    values.put("name", "New metric");
    values.put("status", "DELETED");
    assertError(draftErrors(values), "/status", "invalid_option");
  }

  @Test
  void collectsEveryDirectFieldError() {
    JSONObject values = MetricViewForm.defaults();
    values.put("name", "");
    values.put("matchQuestions", "one question");
    values.getJSONObject("function").put("files", new JSONArray());

    List<ObjectNode> errors = draftErrors(values);

    assertEquals(3, errors.size());
    assertTrue(errors.stream().anyMatch(error -> "/name".equals(error.get("field").asText())));
    assertTrue(errors.stream().anyMatch(error -> "/matchQuestions".equals(error.get("field").asText())));
    assertTrue(errors.stream().anyMatch(error -> "/function/files".equals(error.get("field").asText())));
  }

  @Test
  void reportsValidatorErrorsOnTheContainerTheyValidate() {
    JSONObject values = MetricViewForm.defaults();
    values.put("name", "New metric");
    values.getJSONObject("function").put("parameters",
        JSONArray.of(JSONObject.of("name", "amount", "type", Parameter.TYPE_NUMBER)));
    JSONObject binding = JSONObject.of("name", "First", "description", "", "matchQuestions", new JSONArray(),
        "parameters", new JSONObject());
    values.put("bindings", JSONArray.of(binding));

    List<ObjectNode> missing = draftErrors(values);
    assertError(missing, "/bindings/0/parameters/amount", "required");
    assertEquals("PanelForm.error.parameterValue.required", missing.get(0).get("message").asText());

    binding.put("parameters", JSONObject.of("amount", "not a number"));
    List<ObjectNode> wrongType = draftErrors(values);
    assertError(wrongType, "/bindings/0/parameters/amount", "invalid_number");
    assertEquals("PanelForm.error.parameterValue.number", wrongType.get(0).get("message").asText());
  }

  @Test
  void supportsObjectAndDatasetParametersAndReportsWrongShapesAtEachBindingParameter() {
    MetricView existing = metric();
    Parameter filter = new Parameter();
    filter.setName("filter");
    filter.setType(Parameter.TYPE_ONTOOBJ);
    filter.setValue(JSONObject.of("dept", "sales"));
    Parameter targets = new Parameter();
    targets.setName("targets");
    targets.setType(Parameter.TYPE_DATASET);
    targets.setValue(List.of(JSONObject.of("id", "t1")));
    existing.getFunction().setParameters(new ArrayList<>(List.of(filter, targets)));
    MetricViewBinding preset = binding();
    preset.setParameters(JSONObject.of("filter", JSONObject.of("dept", "ops"), "targets", List.of(JSONObject.of("id", "t2"))));
    existing.setBindings(new ArrayList<>(List.of(preset)));
    stubMetric(existing);

    // Binding fields expose object and object-array JSON schemas and localized labels.
    JSONObject opened = form(objectTarget("m1"));
    JSONArray bindingFields = field(opened, "/bindings").getJSONObject("control").getJSONArray("itemFields");
    assertEquals(List.of("object", "null"),
        field(bindingFields, "/parameters/filter").getJSONObject("valueSchema").getJSONArray("type").toJavaList(String.class));
    assertEquals(List.of("array", "null"),
        field(bindingFields, "/parameters/targets").getJSONObject("valueSchema").getJSONArray("type").toJavaList(String.class));
    assertEquals("object",
        field(bindingFields, "/parameters/targets").getJSONObject("valueSchema").getJSONObject("items").getString("type"));

    // Editing only description preserves existing TYPE_ONTOOBJ and TYPE_DATASET parameters and bindings.
    JSONObject editDesc = objectTarget("m1");
    editDesc.put("values", JSONObject.of("description", "Updated metric description"));
    editDesc.put("changedField", null);
    JSONObject checked = form(editDesc);
    assertEquals(List.of(), errorsOf(checked));
    JSONArray keptParams = checked.getJSONObject("values").getJSONObject("function").getJSONArray("parameters");
    assertEquals(Parameter.TYPE_ONTOOBJ, keptParams.getJSONObject(0).getString("type"));
    assertEquals(JSONObject.of("dept", "sales"), keptParams.getJSONObject(0).getJSONObject("value"));
    assertEquals(Parameter.TYPE_DATASET, keptParams.getJSONObject(1).getString("type"));
    assertEquals(1, keptParams.getJSONObject(1).getJSONArray("value").size());

    // Wrong-shaped binding values report localized errors on each offending parameter.
    JSONObject bad = MetricViewForm.defaults();
    bad.put("name", "Structured metric");
    bad.getJSONObject("function").put("parameters", JSONArray.of(
        JSONObject.of("name", "filter", "type", Parameter.TYPE_ONTOOBJ),
        JSONObject.of("name", "targets", "type", Parameter.TYPE_DATASET)));
    bad.put("bindings", JSONArray.of(JSONObject.of(
        "name", "Invalid preset",
        "description", "",
        "matchQuestions", new JSONArray(),
        "parameters", JSONObject.of("filter", JSONArray.of(JSONObject.of("id", "1")), "targets", JSONObject.of("id", "1")))));
    List<ObjectNode> errors = draftErrors(bad);
    assertEquals(2, errors.size());
    assertEquals("/bindings/0/parameters/filter", errors.get(0).get("field").asText());
    assertEquals("invalid_object", errors.get(0).get("code").asText());
    assertEquals("PanelForm.error.parameterValue.object", errors.get(0).get("message").asText());
    assertEquals("/bindings/0/parameters/targets", errors.get(1).get("field").asText());
    assertEquals("invalid_array", errors.get(1).get("code").asText());
    assertEquals("PanelForm.error.parameterValue.objectArray", errors.get(1).get("message").asText());
  }

  @Test
  void revealsFirstPublicationAccessScopeForNeverPublishedMetricsAndHidesItOncePublished() {
    stubFirstPublicationOptions(true, List.of(
        new ObjectPolicyCandidate("pol-finance", "Finance Team"),
        new ObjectPolicyCandidate("pol-exec", "Executives")));

    // Already published metric: /status does not refresh and publicationAccess never appears.
    MetricView published = metric();
    published.setStatus(MetricView.STATUS_PUBLISHED);
    published.setPreviouslyPublished(true);
    stubMetric(published);
    JSONObject publishedForm = form(objectTarget("m1"));
    assertFalse(field(publishedForm, "/status").getBooleanValue("refreshOnChange"));
    assertNull(findField(publishedForm, "/publicationAccess/kind"));
    assertNull(publishedForm.getJSONObject("values").get("publicationAccess"));

    // Never-published existing metric: /status refreshes on change; no access scope until switched to PUBLISHED.
    MetricView pending = metric();
    pending.setStatus(MetricView.STATUS_PENDING_REVIEW);
    pending.setPreviouslyPublished(false);
    stubMetric(pending);

    JSONObject pendingForm = form(objectTarget("m1"));
    assertTrue(field(pendingForm, "/status").getBooleanValue("refreshOnChange"));
    assertNull(findField(pendingForm, "/publicationAccess/kind"));
    assertNull(pendingForm.getJSONObject("values").get("publicationAccess"));

    // Switching status to PUBLISHED defaults publicationAccess to self and reveals /publicationAccess/kind.
    JSONObject switchToPublished = objectTarget("m1");
    switchToPublished.put("values", JSONObject.of("status", MetricView.STATUS_PUBLISHED));
    switchToPublished.put("changedField", "/status");
    JSONObject firstPublishForm = form(switchToPublished);
    assertEquals("self", firstPublishForm.getJSONObject("values").getJSONObject("publicationAccess").getString("kind"));
    JSONObject kindField = field(firstPublishForm, "/publicationAccess/kind");
    assertTrue(kindField.getBooleanValue("required"));
    assertTrue(kindField.getBooleanValue("refreshOnChange"));
    JSONArray kindOptions = kindField.getJSONObject("control").getJSONArray("options");
    assertEquals(List.of("self", "domain", "policy"),
        kindOptions.stream().map(o -> ((JSONObject) o).getString("value")).toList());
    assertFalse(kindOptions.getJSONObject(2).getBooleanValue("disabled"));
    assertNull(findField(firstPublishForm, "/publicationAccess/policyId"));

    // Selecting policy reveals /publicationAccess/policyId populated with the domain's object policy candidates.
    JSONObject switchToPolicy = objectTarget("m1");
    switchToPolicy.put("values", JSONObject.of(
        "status", MetricView.STATUS_PUBLISHED,
        "publicationAccess", JSONObject.of("kind", "policy")));
    switchToPolicy.put("changedField", "/publicationAccess/kind");
    JSONObject policyForm = form(switchToPolicy);
    JSONObject policyField = field(policyForm, "/publicationAccess/policyId");
    assertTrue(policyField.getBooleanValue("required"));
    JSONArray policyOptions = policyField.getJSONObject("control").getJSONArray("options");
    assertEquals(List.of("pol-finance", "pol-exec"),
        policyOptions.stream().map(o -> ((JSONObject) o).getString("value")).toList());
    assertEquals(List.of("Finance Team", "Executives"),
        policyOptions.stream().map(o -> ((JSONObject) o).getString("label")).toList());

    // Switching back to domain strips stale policyId and hides /publicationAccess/policyId.
    JSONObject backToDomain = objectTarget("m1");
    backToDomain.put("values", JSONObject.of(
        "status", MetricView.STATUS_PUBLISHED,
        "publicationAccess", JSONObject.of("kind", "domain", "policyId", "pol-finance")));
    backToDomain.put("changedField", "/publicationAccess/kind");
    JSONObject domainAgainForm = form(backToDomain);
    assertFalse(domainAgainForm.getJSONObject("values").getJSONObject("publicationAccess").containsKey("policyId"));
    assertNull(findField(domainAgainForm, "/publicationAccess/policyId"));

    // Switching status back to PENDING_REVIEW hides /publicationAccess/* and removes publicationAccess from values.
    JSONObject backToPending = objectTarget("m1");
    backToPending.put("values", JSONObject.of(
        "status", MetricView.STATUS_PENDING_REVIEW,
        "publicationAccess", JSONObject.of("kind", "policy", "policyId", "pol-finance")));
    backToPending.put("changedField", "/status");
    JSONObject pendingAgainForm = form(backToPending);
    assertNull(findField(pendingAgainForm, "/publicationAccess/kind"));
    assertNull(pendingAgainForm.getJSONObject("values").get("publicationAccess"));
    assertTrue(firstPublishForm.getJSONObject("save").getJSONObject("bodySchema")
        .getJSONObject("properties").containsKey("publicationAccess"));
  }

  @Test
  void disablesPolicyOptionWhenDomainHasNoCustomObjectPoliciesAndValidatesDraftPolicy() {
    stubFirstPublicationOptions(true, List.of());
    JSONObject createPublish = JSONObject.of(
        "target", JSONObject.of("kind", "draft"),
        "values", JSONObject.of("status", MetricView.STATUS_PUBLISHED),
        "changedField", "/status");
    JSONObject noPolicyForm = form(createPublish);
    JSONObject policyOption = field(noPolicyForm, "/publicationAccess/kind")
        .getJSONObject("control").getJSONArray("options").getJSONObject(2);
    assertTrue(policyOption.getBooleanValue("disabled"));
    assertEquals("No object policies available in this domain", policyOption.getString("disabledReason"));

    stubFirstPublicationOptions(true, List.of(
        new ObjectPolicyCandidate("pol-finance", "Finance Team")));

    JSONObject missingPolicy = MetricViewForm.defaults();
    missingPolicy.put("name", "Published Draft");
    missingPolicy.put("status", MetricView.STATUS_PUBLISHED);
    missingPolicy.put("publicationAccess", JSONObject.of("kind", "policy"));
    assertError(draftErrors(missingPolicy), "/publicationAccess/policyId", "required");

    JSONObject unknownPolicy = MetricViewForm.defaults();
    unknownPolicy.put("name", "Published Draft");
    unknownPolicy.put("status", MetricView.STATUS_PUBLISHED);
    unknownPolicy.put("publicationAccess", JSONObject.of("kind", "policy", "policyId", "pol-missing"));
    assertError(draftErrors(unknownPolicy), "/publicationAccess/policyId", "invalid_option");

    // Non-policy-manager cannot choose policy.
    stubFirstPublicationOptions(false, List.of());
    JSONObject nonManagerForm = form(createPublish);
    assertEquals(List.of("self", "domain"),
        field(nonManagerForm, "/publicationAccess/kind").getJSONObject("control").getJSONArray("options")
            .stream().map(o -> ((JSONObject) o).getString("value")).toList());
    JSONObject forgedPolicy = MetricViewForm.defaults();
    forgedPolicy.put("name", "Published Draft");
    forgedPolicy.put("status", MetricView.STATUS_PUBLISHED);
    forgedPolicy.put("publicationAccess", JSONObject.of("kind", "policy", "policyId", "pol-finance"));
    assertError(draftErrors(forgedPolicy), "/publicationAccess/kind", "invalid_option");

    stubFirstPublicationOptions(true, List.of(new ObjectPolicyCandidate("pol-finance", "Finance Team")));
    JSONObject validPolicy = MetricViewForm.defaults();
    validPolicy.put("name", "Published Draft");
    validPolicy.put("status", MetricView.STATUS_PUBLISHED);
    validPolicy.put("publicationAccess", JSONObject.of("kind", "policy", "policyId", "pol-finance"));
    assertEquals(List.of(), draftErrors(validPolicy));
  }

  /** A draft the owner does not accept is still a form read: its values come back with the errors. */
  private List<ObjectNode> draftErrors(JSONObject values) {
    JSONObject form = draft(values);
    assertCarries(values, form.getJSONObject("values"));
    return errorsOf(form);
  }

  private JSONObject draft(JSONObject values) {
    JSONObject request = JSONObject.of("target", JSONObject.of("kind", "draft"));
    request.put("values", values);
    request.put("changedField", null);
    return service.form(request, "en", subject("domain-a", "user-1"));
  }

  @SuppressWarnings("unchecked")
  private static List<ObjectNode> errorsOf(JSONObject form) {
    return (List<ObjectNode>) form.get("errors");
  }

  private static void assertError(List<ObjectNode> fields, String field, String code) {
    assertEquals(1, fields.size());
    ObjectNode error = fields.get(0);
    assertEquals(field, error.get("field").asText());
    assertEquals(code, error.get("code").asText());
    assertFalse(error.get("message").asText().isBlank());
  }

  private JSONObject form(JSONObject request) {
    return service.form(request, "en", subject("domain-a", "user-1"));
  }

  private JSONObject objectTarget(String id) {
    return JSONObject.of("target", JSONObject.of(
        "kind", "object", "objectType", "platform:MetricView", "primaryKey", id));
  }

  private void stubMetric(MetricView metric) {
    when(metricViewDao.queryById("m1", "domain-a")).thenReturn(new Object[]{copyMetric(metric), metric.getFunction().getId()});
    when(functionDao.queryById(metric.getFunction().getId())).thenAnswer(call -> copyFunction(metric.getFunction()));
  }

  private MetricView metric() {
    Function function = new Function();
    function.setId("f1");
    function.setName("Revenue function");
    function.setOrigin(Function.ORIGIN_USER);
    function.setOperation(Function.OPERATION_READ);
    function.setDomainId("domain-a");
    function.setFiles(List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint('{\"answer\":[]}')")));
    Parameter amountParam = new Parameter();
    amountParam.setName("amount");
    amountParam.setType(Parameter.TYPE_NUMBER);
    Parameter labelsParam = new Parameter();
    labelsParam.setName("labels");
    labelsParam.setType(Parameter.TYPE_STRING_ARRAY);
    function.setParameters(new ArrayList<>(List.of(amountParam, labelsParam)));
    ReturnDef returnDef = new ReturnDef();
    returnDef.setColumnLabels(JSONObject.of("amount", "Amount"));
    function.setReturnDef(returnDef);
    function.setLogic("Sum the amounts");
    MetricView metric = new MetricView();
    metric.setId("m1");
    metric.setName("Revenue");
    metric.setDescription("Revenue by amount");
    metric.setOrigin(MetricView.ORIGIN_USER);
    metric.setStatus(MetricView.STATUS_PUBLISHED);
    metric.setDomainId("domain-a");
    metric.setMatchQuestions(new HashSet<>(Set.of("revenue")));
    metric.setBindings(new ArrayList<>(List.of(binding())));
    metric.setFunction(function);
    metric.setCreatedBy("u1");
    return metric;
  }

  private MetricViewBinding binding() {
    MetricViewBinding binding = new MetricViewBinding();
    binding.setId("b1");
    binding.setName("First");
    binding.setDescription("");
    binding.setMatchQuestions(new HashSet<>());
    binding.setParameters(JSONObject.of("amount", 10, "labels", List.of("a")));
    return binding;
  }

  private static MetricView copyMetric(MetricView metric) {
    return JSON.parseObject(
        JSON.toJSONString(metric, com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue), MetricView.class);
  }

  private static Function copyFunction(Function function) {
    return JSON.parseObject(
        JSON.toJSONString(function, com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue), Function.class);
  }

  private static JSONObject asset(Object value) {
    return JSON.parseObject(JSON.toJSONString(value, com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue));
  }

  private static JSONObject findField(JSONObject form, String path) {
    for (Object item : form.getJSONArray("fields"))
      if (path.equals(((JSONObject) item).getString("path"))) return (JSONObject) item;
    return null;
  }

  private static JSONObject field(JSONObject form, String path) {
    return field(form.getJSONArray("fields"), path);
  }

  private static JSONObject field(JSONArray fields, String path) {
    for (Object item : fields)
      if (path.equals(((JSONObject) item).getString("path"))) return (JSONObject) item;
    throw new AssertionError("No field " + path);
  }

  /** The form returns every value the request gave, laid over the current definition. */
  private static void assertCarries(JSONObject given, JSONObject returned) {
    for (String key : given.keySet()) {
      Object value = given.get(key);
      if (value instanceof JSONObject object && returned.get(key) instanceof JSONObject laid) assertCarries(object, laid);
      else assertEquals(JSON.parse(JSON.toJSONString(value)), JSON.parse(JSON.toJSONString(returned.get(key))), key);
    }
  }
}
