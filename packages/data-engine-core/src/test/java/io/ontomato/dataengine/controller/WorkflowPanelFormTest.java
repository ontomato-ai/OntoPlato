package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.workflow.RunContract;
import io.ontomato.dataengine.bean.workflow.StepActorPolicy;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class WorkflowPanelFormTest {
    private static final LangService TEXT = (locale, key) -> locale + "|" + key;
    private static final String WARNING = "en|panels.workflow.automaticReserved";

    @Test
    void detailPresentsStoredValuesAndMakesAllNestedFieldsReadOnly() {
        var contract = new RunContract();
        contract.setClassName("Order");
        contract.setStatusDone(List.of("done"));

        var rule = new StepActorPolicy();
        rule.setMode("rule");
        rule.setParameters(Map.of("amount", 10));
        var fixed = new WorkflowStep();
        fixed.setActionType("execute");
        fixed.setInvocationMode("automatic");
        fixed.setCaseScoped(true);
        fixed.setActorPolicy(rule);
        fixed.setInputBindings(Map.of("amount", "requestedAmount"));

        var automatic = new WorkflowStep();
        automatic.setInvocationMode("automatic");
        var workflow = new Workflow();
        workflow.setId("wf-1");
        workflow.setName("Restock flow");
        workflow.setRunContract(contract);
        workflow.setSteps(List.of(fixed, automatic));

        JSONObject form = WorkflowPanelForm.describe(TEXT, "en", emptyFacts(), workflow, Map.of("name", "Draft"));

        assertReadOnly(form.getJSONArray("fields"), true);
        assertEquals(WARNING, invocation(form).getString("warning"));
        JSONObject values = form.getJSONObject("values");
        assertEquals("Restock flow", values.getString("name"));
        JSONObject contractValues = values.getJSONObject("runContract");
        assertEquals("Order", contractValues.getString("className"));
        assertEquals(List.of("done"), contractValues.get("statusDone"));
        assertTrue(contractValues.getJSONArray("statusOpen").isEmpty());
        JSONArray steps = values.getJSONArray("steps");
        JSONObject projected = steps.getJSONObject(0);
        assertEquals("fixed", projected.getString("invocationChoice"));
        assertFalse(projected.containsKey("actionType"));
        assertFalse(projected.containsKey("invocationMode"));
        assertTrue(projected.getBooleanValue("caseScoped"));
        assertEquals(Map.of("amount", "requestedAmount"), projected.get("inputBindings"));
        JSONObject policy = projected.getJSONObject("actorPolicy");
        assertEquals(Map.of("amount", 10), policy.get("parameters"));
        assertTrue(policy.getJSONObject("parameterBindings").isEmpty());
        assertTrue(policy.getJSONObject("valueMap").isEmpty());
        JSONObject automaticValues = steps.getJSONObject(1);
        assertEquals("automatic", automaticValues.getString("invocationChoice"));
        assertFalse(automaticValues.getBooleanValue("caseScoped"));
        assertEquals("none", automaticValues.getJSONObject("actorPolicy").getString("mode"));
    }

    @Test
    void createKeepsRequestValuesAndOffersOnlyAdmittedOptions() {
        JSONObject facts = JSONObject.of(
                "subjects", JSONArray.of(
                        JSONObject.of("id", "alice", "loginCode", "a", "displayName", "Alice"),
                        JSONObject.of("id", "bob", "loginCode", "bob-login")),
                "actions", List.of(
                        JSONObject.of("id", "act-1", "name", "Buy", "status", "PUBLISHED"),
                        JSONObject.of("id", "act-2", "name", "Ship", "status", "PENDING_REVIEW"),
                        JSONObject.of("id", "act-3", "name", "Inspect"),
                        JSONObject.of("id", null, "name", "Unknown")));
        Map<String, Object> values = new LinkedHashMap<>();
        values.put("name", "Work in progress");
        values.put("runContract", null);
        values.put("steps", List.of(Map.of("invocationChoice", "automatic")));

        JSONObject form = WorkflowPanelForm.describe(TEXT, "en", facts, null, values);

        assertEquals(values, form.getJSONObject("values"));
        assertReadOnly(form.getJSONArray("fields"), false);
        JSONObject invocation = invocation(form);
        assertTrue(invocation.getBooleanValue("refreshOnChange"));
        assertEquals(WARNING, invocation.getString("warning"));

        JSONObject actions = actionControl(form);
        assertTrue(actions.getBooleanValue("allowCreate"));
        assertEquals(List.of(Map.of("value", "act-1", "label", "Buy"), Map.of("value", "act-3", "label", "Inspect")),
                optionLabels(actions));
        JSONObject principals = principalControl(form, "rule");
        assertTrue(principals.getBooleanValue("allowCreate"));
        assertEquals(List.of(Map.of("value", "alice", "label", "Alice (a)"),
                Map.of("value", "bob", "label", "bob-login (bob-login)")), optionLabels(principals));
        assertEquals(optionLabels(principals), optionLabels(principalControl(form, "agent")));
        JSONObject variants = field(stepFields(form), "/actorPolicy").getJSONObject("control").getJSONObject("variants");
        assertFalse(field(variants.getJSONArray("rule"), "/executionPrincipalId").getBooleanValue("required"));
        assertTrue(field(variants.getJSONArray("agent"), "/executionPrincipalId").getBooleanValue("required"));
    }

    @Test
    void createWithAnEmptyDirectoryAndNoAutomaticStepKeepsSelectorsWithoutOptions() {
        JSONObject form = WorkflowPanelForm.describe(TEXT, "en", emptyFacts(), null, null);

        assertTrue(actionControl(form).getJSONArray("options").isEmpty());
        assertTrue(principalControl(form, "agent").getJSONArray("options").isEmpty());
        assertFalse(invocation(form).containsKey("warning"));
        assertTrue(form.getJSONArray("errors").isEmpty());
    }

    @Test
    void exposesTheWorkflowSaveSchemaForFormConsumers() {
        JSONObject form = WorkflowPanelForm.describe(TEXT, "en", emptyFacts(), null, null);
        JSONObject save = form.getJSONObject("save");
        assertEquals("POST", save.getString("method"));
        assertEquals(WorkflowPanelOperations.SAVE_PATH, save.getString("path"));
        JSONObject schema = save.getJSONObject("bodySchema");
        assertEquals(List.of("name"), schema.getJSONArray("required"));
        assertFalse(schema.getBooleanValue("additionalProperties"));
        JSONObject steps = schema.getJSONObject("properties").getJSONObject("steps");
        JSONObject step = steps.getJSONObject("items");
        assertTrue(step.getBooleanValue("additionalProperties"));
        JSONObject properties = step.getJSONObject("properties");
        assertEquals("#/properties/description", properties.getJSONObject("name").getString("$ref"));
        assertTrue(properties.getJSONObject("invocationChoice").getJSONArray("enum").contains("fixed"));
        assertFalse(properties.containsKey("invocationMode"));
        assertFalse(properties.containsKey("actionType"));
    }

    @Test
    void panelSaveBindsTheActualWorkflowAndRejectsInvalidValuesBeforeWriting() throws Exception {
        var workflows = mock(WorkflowService.class);
        var controller = new WorkflowController();
        ReflectionTestUtils.setField(controller, "workflowService", workflows);
        ReflectionTestUtils.setField(controller, "workflowDao", mock(WorkflowDao.class));
        var mvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new BaseControllerAdvice())
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        var user = mock(User.class);
        when(user.getId()).thenReturn("caller");
        when(user.getDomainId()).thenReturn("my-domain");
        when(workflows.save(any())).thenAnswer(call -> {
            Workflow workflow = call.getArgument(0);
            assertEquals("caller", workflow.getCreatedBy());
            assertEquals("my-domain", workflow.getDomainId());
            assertEquals("Restock", workflow.getName());
            assertEquals("Order", workflow.getRunClassName());
            assertEquals(List.of("done"), workflow.getRunContract().getStatusDone());
            assertEquals(3, workflow.getSteps().size());
            var fixed = workflow.getSteps().getFirst();
            assertEquals(1, fixed.getStepNo());
            assertEquals("buyer", fixed.getRoleCode());
            assertEquals("execute", fixed.getActionType());
            assertEquals("manual", fixed.getInvocationMode());
            assertFalse(fixed.getCaseScoped());
            assertEquals("principal", fixed.getActorPolicy().getPrincipalField());
            assertEquals(Map.of("limit", 20), fixed.getActorPolicy().getParameters());
            assertEquals(Map.of(), fixed.getActorPolicy().getParameterBindings());
            assertEquals(Map.of(), fixed.getActorPolicy().getValueMap());
            var automatic = workflow.getSteps().get(1);
            assertEquals(2, automatic.getStepNo());
            assertEquals("approve", automatic.getActionType());
            assertEquals("automatic", automatic.getInvocationMode());
            assertTrue(automatic.getCaseScoped());
            assertEquals("none", automatic.getActorPolicy().getMode());
            var manual = workflow.getSteps().getLast();
            assertEquals(4, manual.getStepNo());
            assertEquals("manual", manual.getInvocationMode());
            assertEquals("actor-agent", manual.getActorPolicy().getAgentId());
            assertEquals("principal-id", manual.getActorPolicy().getExecutionPrincipalId());
            assertEquals("Choose an assignee.", manual.getActorPolicy().getInstruction());
            workflow.setId("wf-1");
            return workflow;
        });

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(user);
            String blankName = """
                    {"name":" ","steps":[]}
                    """;
            assertSaveRejected(mvc, Locale.ENGLISH, blankName, "Enter a workflow name at /name.");
            assertSaveRejected(mvc, Locale.SIMPLIFIED_CHINESE, blankName, "请在 /name 填写流程名称。");

            String invalidPolicy = """
                    {"name":"Restock","steps":[{"actionId":"buy","actorPolicy":{"mode":"rule","%s":[]}}]}
                    """;
            assertSaveRejected(mvc, Locale.ENGLISH, invalidPolicy.formatted("parameters"),
                    "Enter a JSON object at /steps/0/actorPolicy/parameters.");
            for (String field : List.of("parameters", "parameterBindings", "valueMap")) {
                assertSaveRejected(mvc, Locale.SIMPLIFIED_CHINESE, invalidPolicy.formatted(field),
                        "请在 /steps/0/actorPolicy/" + field + " 填写 JSON 对象。");
            }
            verifyNoInteractions(workflows);

            mvc.perform(post("/workflow/panel/save").contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"name":" Restock ","runClassName":"LegacyOrder","createdBy":"forged","domainId":"other-domain",
                             "runContract":{"className":"Order","statusDone":["done"]},"steps":[
                                {"name":"Empty step","roleCode":" ","actionId":""},
                                {"name":"Check","roleCode":"buyer","invocationChoice":"fixed",
                                 "actorPolicy":{"mode":"rule","parameters":{"limit":20}}},
                                {"name":"Order","actionId":"buy","invocationChoice":"automatic","caseScoped":true},
                                {"stepNo":4,"actionId":"request","actorPolicy":{
                                 "mode":"agent","agentId":" actor-agent ","executionPrincipalId":" principal-id ",
                                 "instruction":" Choose an assignee. "}}
                             ]}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.kind").value("success"))
                    .andExpect(jsonPath("$.data.id").value("wf-1"));
        }
    }

    private static void assertSaveRejected(MockMvc mvc, Locale locale, String body, String message) throws Exception {
        mvc.perform(post("/workflow/panel/save").locale(locale).contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.kind").value("refusal"))
                .andExpect(jsonPath("$.code").value("INVALID_REQUEST"))
                .andExpect(jsonPath("$.message").value(message));
    }

    private static JSONObject emptyFacts() {
        return JSONObject.of("subjects", new JSONArray(), "actions", new JSONArray());
    }

    private static void assertReadOnly(JSONArray fields, boolean expected) {
        for (int i = 0; i < fields.size(); i++) {
            JSONObject field = fields.getJSONObject(i);
            assertEquals(expected, field.getBooleanValue("readOnly"), field.getString("path"));
            JSONObject control = field.getJSONObject("control");
            switch (control.getString("kind")) {
                case "object" -> {
                    assertReadOnly(control.getJSONArray("fields"), expected);
                    JSONObject variants = control.getJSONObject("variants");
                    if (variants != null)
                        for (String variant : variants.keySet()) assertReadOnly(variants.getJSONArray(variant), expected);
                }
                case "object-array" -> assertReadOnly(control.getJSONArray("itemFields"), expected);
                default -> {}
            }
        }
    }

    private static List<Map<String, String>> optionLabels(JSONObject control) {
        return control.getJSONArray("options").stream().map(item -> (JSONObject) item)
                .map(option -> Map.of("value", option.getString("value"), "label", option.getString("label")))
                .toList();
    }

    private static JSONObject invocation(JSONObject form) {
        return field(stepFields(form), "/invocationChoice");
    }

    private static JSONObject actionControl(JSONObject form) {
        return field(stepFields(form), "/actionId").getJSONObject("control");
    }

    private static JSONObject principalControl(JSONObject form, String mode) {
        JSONObject variants = field(stepFields(form), "/actorPolicy").getJSONObject("control").getJSONObject("variants");
        return field(variants.getJSONArray(mode), "/executionPrincipalId").getJSONObject("control");
    }

    private static JSONArray stepFields(JSONObject form) {
        return field(form.getJSONArray("fields"), "/steps").getJSONObject("control").getJSONArray("itemFields");
    }

    private static JSONObject field(JSONArray fields, String path) {
        for (int i = 0; i < fields.size(); i++) {
            JSONObject field = fields.getJSONObject(i);
            if (path.equals(field.getString("path"))) return field;
        }
        throw new AssertionError("No field " + path);
    }
}
