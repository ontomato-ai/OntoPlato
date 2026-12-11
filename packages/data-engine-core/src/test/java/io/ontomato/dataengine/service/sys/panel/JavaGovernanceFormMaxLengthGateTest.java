package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.applications.ApplicationCatalogueForm;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.controller.BussinessKnowledgeForm;
import io.ontomato.dataengine.controller.WorkflowPanelForm;
import io.ontomato.dataengine.service.ActionForm;
import io.ontomato.dataengine.service.FunctionForm;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.KnowledgeTagConfig;
import io.ontomato.dataengine.service.MetricViewForm;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.impl.LangServiceImpl;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * Lightweight contract tests for Java panel form maxLength single-source generation and the sole
 * {@code PanelForm.error.valueTooLong} copy across all 8 supported locales.
 */
class JavaGovernanceFormMaxLengthGateTest {

    private static final List<String> SUPPORTED_LOCALES =
            List.of("en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar");

    private static LangServiceImpl langService;
    private static KnowledgeTagConfig knowledgeTagConfig;

    @BeforeAll
    static void loadLanguagePacks() throws Exception {
        langService = new LangServiceImpl();
        Map<String, JSONArray> packs = new HashMap<>();
        for (String locale : SUPPORTED_LOCALES) {
            packs.put(locale, JSON.parseArray(Files.readString(Path.of("conf-defaults/lang/" + locale + ".json"))));
        }
        ReflectionTestUtils.setField(langService, "langMap", packs);
        knowledgeTagConfig = new KnowledgeTagConfig(
                JSON.parseObject(Files.readString(Path.of("conf-defaults/business-knowledge.json"))));
    }

    @Test
    void singleValueTooLongCopyCoversAllEightLocales() {
        for (String locale : SUPPORTED_LOCALES) {
            String fromLangService = PanelFormFields.valueTooLongMessage(langService, locale, 500);
            String fromStaticPack = PanelFormFields.valueTooLongMessage(locale, 500);
            assertEquals(fromLangService, fromStaticPack, "Static and LangService copy diverged for " + locale);
            assertTrue(fromStaticPack.contains("500"), "Missing {max} substitution for " + locale);
            assertFalse(fromStaticPack.contains("{max}"), "Unreplaced {max} placeholder for " + locale);
        }
        assertEquals("最多 500 个字符。", PanelFormFields.valueTooLongMessage("zh-CN", 500));
    }

    @Test
    void textFieldHelperKeepsControlAndSchemaMaxLengthInSync() {
        JSONObject direct = PanelFormFields.textField(
                "/name", "Name", false, null, 120, true, false, null, null, false);
        assertEquals(120, direct.getJSONObject("control").getInteger("maxLength"));
        assertEquals(120, direct.getJSONObject("valueSchema").getInteger("maxLength"));

        JSONObject syncedFromAnyOf = PanelFormFields.field(
                "/className",
                "Class",
                PanelFormFields.text(false),
                JSONObject.of("anyOf", JSONArray.of(PanelFormFields.stringSchema(255), PanelFormFields.schema("null"))),
                false, false, null, null, false);
        assertEquals(255, syncedFromAnyOf.getJSONObject("control").getInteger("maxLength"));
    }

    @Test
    void staticFormsDeclareBoundedMaxLengthsAndRejectOverlongInputWithValueTooLong() {
        JSONObject knowledgeForm = BussinessKnowledgeForm.describe(
                "en", "d1", Map.of("target", Map.of("kind", "draft")),
                mock(KnowledgeService.class), langService, knowledgeTagConfig);
        assertFieldMaxLength(knowledgeForm, "/knowledgeTitle", BussinessKnowledgeForm.TITLE_MAX_LENGTH);

        JSONObject functionForm = FunctionForm.describe(
                FunctionForm.defaultValues(), List.of(), false, null, null, "en", langService);
        assertFieldMaxLength(functionForm, "/name", FunctionForm.NAME_MAX_LENGTH);

        JSONObject actionForm = ActionForm.describe(
                ActionForm.defaultValues(), List.of(), null, null, true, new JSONArray(), "en", langService);
        assertFieldMaxLength(actionForm, "/name", ActionForm.NAME_MAX_LENGTH);
        assertFieldMaxLength(actionForm, "/function/name", FunctionForm.NAME_MAX_LENGTH);

        JSONObject metricForm = MetricViewForm.describe(
                MetricViewForm.defaults(), List.of(), null, "en", langService);
        assertFieldMaxLength(metricForm, "/name", MetricViewForm.NAME_MAX_LENGTH);
        assertFieldMaxLength(metricForm, "/function/name", FunctionForm.NAME_MAX_LENGTH);

        JSONObject workflowForm = WorkflowPanelForm.describe(
                langService, "en", JSONObject.of("actions", new JSONArray(), "subjects", new JSONArray()), null, null);
        assertFieldMaxLength(workflowForm, "/name", WorkflowPanelForm.NAME_MAX_LENGTH);

        ApplicationCatalogueForm appForm = new ApplicationCatalogueForm(Locale.forLanguageTag("zh-CN"));
        JSONObject invalidApp = JSONObject.of(
                "names", JSONObject.of("en", "Demo"),
                "descriptions", JSONObject.of("en", "Desc"),
                "icon", "x".repeat(ApplicationCatalogueForm.ICON_MAX_LENGTH + 1));
        JSONArray appErrors = appForm.identity(JSONObject.of("id", "app-1"), invalidApp).getJSONArray("errors");
        assertEquals(1, appErrors.size());
        ObjectNode iconErr = (ObjectNode) appErrors.get(0);
        assertEquals("/icon", iconErr.get("field").asText());
        assertEquals("value_too_long", iconErr.get("code").asText());
        assertEquals("最多 64 个字符。", iconErr.get("message").asText());

        OwnerFieldRefusal refusal = assertThrows(OwnerFieldRefusal.class,
                () -> BussinessKnowledgeForm.requireValidTitle("a".repeat(501), "zh-CN", langService));
        assertSingleFieldTooLong(refusal.errors(), "/knowledgeTitle", "最多 500 个字符。");

        Function fn = new Function();
        fn.setName("f".repeat(256));
        assertSingleFieldTooLong(
                assertThrows(OwnerFieldRefusal.class,
                        () -> FunctionForm.requireValidLengths(fn, "", "zh-CN", langService)).errors(),
                "/name", "最多 255 个字符。");

        Action action = new Action();
        action.setName("ok");
        action.setFunction(fn);
        assertSingleFieldTooLong(
                assertThrows(OwnerFieldRefusal.class,
                        () -> ActionForm.requireValidLengths(action, "zh-CN", langService)).errors(),
                "/function/name", "最多 255 个字符。");

        MetricView metric = new MetricView();
        metric.setName("m".repeat(256));
        assertSingleFieldTooLong(
                assertThrows(OwnerFieldRefusal.class,
                        () -> MetricViewForm.requireValidLengths(metric, "zh-CN", langService)).errors(),
                "/name", "最多 255 个字符。");

        Workflow wf = new Workflow();
        wf.setName("ok");
        wf.setRunClassName("c".repeat(256));
        assertSingleFieldTooLong(
                assertThrows(OwnerFieldRefusal.class,
                        () -> WorkflowPanelForm.requireValidLengths(wf, "zh-CN", langService)).errors(),
                "/runContract/className", "最多 255 个字符。");
    }

    private static void assertFieldMaxLength(JSONObject form, String path, int expected) {
        JSONArray fields = form.getJSONArray("fields");
        assertNotNull(fields);
        for (int i = 0; i < fields.size(); i++) {
            JSONObject field = fields.getJSONObject(i);
            if (path.equals(field.getString("path"))) {
                assertEquals(expected, field.getJSONObject("control").getInteger("maxLength"), path + " control.maxLength");
                assertEquals(expected, field.getJSONObject("valueSchema").getInteger("maxLength"), path + " valueSchema.maxLength");
                return;
            }
        }
        throw new AssertionError("Field not found: " + path);
    }

    private static void assertSingleFieldTooLong(List<ObjectNode> errors, String field, String expectedMessage) {
        assertEquals(1, errors.size());
        ObjectNode err = errors.get(0);
        assertEquals(field, err.get("field").asText());
        assertEquals("value_too_long", err.get("code").asText());
        assertEquals(expectedMessage, err.get("message").asText());
    }
}
