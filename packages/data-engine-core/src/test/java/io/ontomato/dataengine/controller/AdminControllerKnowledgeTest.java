package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.test.util.ReflectionTestUtils;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.KnowledgeEntity;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.agent.PendingKnowledgeService;
import io.ontomato.dataengine.util.SpringBeanUtil;

/**
 * Knowledge without content, and edits or deletes without an ID, used to be skipped while the endpoints still answered
 * success, so the caller reported a save or delete that never happened.
 */
class AdminControllerKnowledgeTest {

	private final AdminController controller = new AdminController();
	private final KnowledgeService knowledgeService = mock(KnowledgeService.class);
	private final PendingKnowledgeService submissions = mock(PendingKnowledgeService.class);
	private final User user = mock(User.class);

	@BeforeEach
	void wire() {
		SaTokenIdentityService identityService = mock(SaTokenIdentityService.class);
		when(identityService.getCurrentUser()).thenReturn(user);
		GenericApplicationContext context = new GenericApplicationContext();
		context.registerBean(SaTokenIdentityService.class, () -> identityService);
		context.refresh();
		new SpringBeanUtil().setApplicationContext(context);

		LangService langService = mock(LangService.class);
		when(langService.get(any(), anyString())).thenAnswer(call -> call.getArgument(0) + ":" + call.getArgument(1));
		ReflectionTestUtils.setField(controller, "knowledgeService", knowledgeService);
		ReflectionTestUtils.setField(controller, "langService", langService);
		when(submissions.submissions("domain-a")).thenReturn(Map.of());
		ReflectionTestUtils.setField(controller, "pendingKnowledgeService", submissions);

		when(user.getDomainId()).thenReturn("domain-a");
		var stored = new KnowledgeEntity();
		stored.setKnowledgeID("k1");
		stored.setKnowledgeTitle("Refund rule");
		stored.setKnowledgeText("Within 7 days");
		stored.setKnowledgeTags(List.of("Business"));
		stored.setStatus(0);
		when(knowledgeService.getBussinessKnowledge("domain-a")).thenReturn(Map.of("k1", stored));
	}

	private void verifyNothingSaved() {
		verify(knowledgeService, never()).addBussinessKnowledge(any(), any(), any(), anyInt(), any(), any());
		verify(knowledgeService, never()).editBussinessKnowledge(any(), any(), any(), anyInt(), any(), any());
	}

	private static JSONObject payload(String id, String text) {
		return new JSONObject()
				.fluentPut("knowledgeID", id)
				.fluentPut("knowledgeTitle", "Refund rule")
				.fluentPut("knowledgeText", text)
				.fluentPut("knowledgeTags", List.of("Business"))
				.fluentPut("status", 1);
	}

	private static void assertRefused(JSONObject ret) {
		assertRefused("Admin.knowledge.textRequired", ret);
	}

	private static void assertRefused(String key, JSONObject ret) {
		assertFalse(ret.getBooleanValue("success"), ret.toString());
		assertEquals("zh-CN:" + key, ret.getString("message"));
	}

	@Test
	void addAndEditRefuseEmptyOrBlankContentInTheRequestLanguageWithoutSaving() {
		assertRefused(controller.addBussinessKnowledge("zh-CN", payload("", "")));
		assertRefused(controller.addBussinessKnowledge("zh-CN", payload("", "  \n ")));
		assertRefused(controller.editBussinessKnowledge("zh-CN", payload("k1", "")));
		assertRefused(controller.editBussinessKnowledge("zh-CN", payload("k1", "   ")));
		verifyNothingSaved();
	}

	@Test
	void addAnswersTheIdTheStoreAssignedSoAPageCanAddressTheEntryItCreated() {
		when(knowledgeService.addBussinessKnowledge("", "Refund rule", "Within 7 days", 1, List.of("Business"), user))
				.thenReturn("knowledge_0b5d");

		JSONObject ret = controller.addBussinessKnowledge("en", payload("", "Within 7 days"));

		assertTrue(ret.getBooleanValue("success"), ret.toString());
		assertEquals("knowledge_0b5d", ret.getJSONObject("data").getString("id"));
	}

	@Test
	void editAndDeleteRefuseAMissingOrBlankIdInTheRequestLanguageWithoutTouchingTheStore() {
		assertRefused("Admin.knowledge.idRequired", controller.editBussinessKnowledge("zh-CN", payload(null, "Within 7 days")));
		assertRefused("Admin.knowledge.idRequired", controller.editBussinessKnowledge("zh-CN", payload(" ", "Within 7 days")));
		assertRefused("Admin.knowledge.idRequired", controller.delBussinessKnowledge("zh-CN", new JSONObject()));
		assertRefused("Admin.knowledge.idRequired",
				controller.delBussinessKnowledge("zh-CN", new JSONObject().fluentPut("knowledgeID", "")));
		verifyNoInteractions(knowledgeService);
	}

	@Test
	void entriesCarryTheirFirstSubmissionSourceForTheKnowledgePage() {
		when(submissions.submissions("domain-a")).thenReturn(Map.of("k1", JSONObject.of(
				"session_id", "11111111-1111-4111-8111-111111111111",
				"run_id", "22222222-2222-4222-8222-222222222222",
				"quote", "学院算到学校这一级")));

		JSONObject ret = controller.getBussinessKnowledge(new JSONObject());

		assertTrue(ret.getBooleanValue("success"), ret.toString());
		var submission = ret.getJSONObject("data").getJSONObject("k1").getJSONObject("submission");
		assertEquals("11111111-1111-4111-8111-111111111111", submission.getString("sessionId"));
		assertEquals("22222222-2222-4222-8222-222222222222", submission.getString("runId"));
		assertEquals("学院算到学校这一级", submission.getString("quote"));
	}

	@Test
	void panelApproveApprovesPendingEntriesInOneRequestAndRefusesInvalidStatesWithoutWriting() {
		var pending = knowledgeService.getBussinessKnowledge("domain-a").get("k1");
		var approved = new KnowledgeEntity();
		approved.setKnowledgeID("approved");
		approved.setKnowledgeTitle("Already approved");
		approved.setKnowledgeText("Approved rule");
		approved.setStatus(1);
		var untagged = new KnowledgeEntity();
		untagged.setKnowledgeID("untagged");
		untagged.setKnowledgeTitle("Legacy rule");
		untagged.setKnowledgeText("Legacy body");
		var blankText = new KnowledgeEntity();
		blankText.setKnowledgeID("blank");
		blankText.setKnowledgeTitle("Blank body");
		blankText.setKnowledgeText("   ");
		blankText.setStatus(0);
		when(knowledgeService.getBussinessKnowledge("domain-a")).thenReturn(Map.of(
				"k1", pending, "approved", approved, "untagged", untagged, "blank", blankText));

		LocaleContextHolder.setLocale(Locale.ENGLISH);
		try {
			var pendingReceipt = controller.approvePanelKnowledge("en", approveCall("k1")).getBody();
			assertEquals(JSONObject.of("kind", "success", "data", JSONObject.of()), pendingReceipt);
			verify(knowledgeService).editBussinessKnowledge("k1", "Refund rule", "Within 7 days", 1, List.of("Business"), user);

			var untaggedReceipt = controller.approvePanelKnowledge("en", approveCall("untagged")).getBody();
			assertEquals(JSONObject.of("kind", "success", "data", JSONObject.of()), untaggedReceipt);
			verify(knowledgeService).editBussinessKnowledge("untagged", "Legacy rule", "Legacy body", 1, List.of(), user);
			assertNull(untagged.getKnowledgeTags());

			var outsideReceipt = controller.approvePanelKnowledge("en", approveCall("outside")).getBody();
			assertEquals(JSONObject.of("kind", "refusal", "code", "KNOWLEDGE_APPROVE_REFUSED",
					"message", "Business knowledge outside is not in this domain"), outsideReceipt);

			var approvedReceipt = controller.approvePanelKnowledge("en", approveCall("approved")).getBody();
			assertEquals(JSONObject.of("kind", "refusal", "code", "KNOWLEDGE_APPROVE_REFUSED",
					"message", "This business knowledge entry is already approved."), approvedReceipt);

			var blankReceipt = controller.approvePanelKnowledge("zh-CN", approveCall("blank")).getBody();
			assertEquals(JSONObject.of("kind", "refusal", "code", "KNOWLEDGE_APPROVE_REFUSED",
					"message", "zh-CN:Admin.knowledge.textRequired"), blankReceipt);

			verify(knowledgeService, never()).editBussinessKnowledge(eq("outside"), any(), any(), anyInt(), any(), any());
			verify(knowledgeService, never()).editBussinessKnowledge(eq("approved"), any(), any(), anyInt(), any(), any());
			verify(knowledgeService, never()).editBussinessKnowledge(eq("blank"), any(), any(), anyInt(), any(), any());
		} finally {
			LocaleContextHolder.resetLocaleContext();
		}
	}

	@Test
	void panelApproveRefusesMalformedTagsWithoutTouchingStorage() {
		var entry = new KnowledgeEntity();
		entry.setKnowledgeID("malformed");
		entry.setKnowledgeTitle("Older entry");
		entry.setKnowledgeText("Body");
		entry.setKnowledgeTags(Arrays.asList("topic", null));
		when(knowledgeService.getBussinessKnowledge("domain-a")).thenReturn(Map.of("malformed", entry));

		var receipt = controller.approvePanelKnowledge("en", approveCall("malformed")).getBody();
		assertEquals("refusal", receipt.getString("kind"));
		assertEquals("PANEL_READ_OWNER_RESPONSE_INVALID", receipt.getString("code"));
		verifyNothingSaved();
	}

	private static BusinessKnowledgePanelOperations.ApproveCall approveCall(String id) {
		return new BusinessKnowledgePanelOperations.ApproveCall(
				new BusinessKnowledgePanelOperations.Target("object", BussinessKnowledgeForm.OBJECT_TYPE, id),
				Map.of());
	}

	@Test
	void deleteImpactNamesOnlyTheSelectedEntriesAndRefusesAnOutsideTarget() {
		LocaleContextHolder.setLocale(Locale.ENGLISH);
		try {
			var reply = controller.inspectPanelKnowledgeDelete(calls("k1"));
			assertEquals(JSONObject.of("total", 1, "summary", "This deletes the selected business knowledge (1 in total).",
					"objects", List.of(JSONObject.of("target", JSONObject.of("objectType", BussinessKnowledgeForm.OBJECT_TYPE,
							"primaryKey", "k1"), "label", "Refund rule"))), reply.getJSONObject("data"));
			var refused = controller.inspectPanelKnowledgeDelete(calls("k1", "outside"));
			assertEquals("KNOWLEDGE_UNAVAILABLE", refused.getString("code"));
			verify(knowledgeService, never()).delBussinessKnowledge(any(), any());
		} finally {
			LocaleContextHolder.resetLocaleContext();
		}
	}

	private static BusinessKnowledgePanelOperations.SelectedCalls calls(String... ids) {
		return new BusinessKnowledgePanelOperations.SelectedCalls(Arrays.stream(ids).map(id ->
				new BusinessKnowledgePanelOperations.SelectedCall(new BusinessKnowledgePanelOperations.Target(
						"object", BussinessKnowledgeForm.OBJECT_TYPE, id))).toList());
	}

	@Test
	void deleteWithAnIdDeletesIt() {
		assertTrue(controller.delBussinessKnowledge("en", new JSONObject().fluentPut("knowledgeID", "k1")).getBooleanValue("success"));
		verify(knowledgeService).delBussinessKnowledge("k1", user);
	}

	@Test
	void contentIsTrimmedAndSaved() {
		assertTrue(controller.addBussinessKnowledge("en", payload("", "  Within 7 days ")).getBooleanValue("success"));
		verify(knowledgeService).addBussinessKnowledge("", "Refund rule", "Within 7 days", 1, List.of("Business"), user);

		assertTrue(controller.editBussinessKnowledge("en", payload("k1", "Within 14 days")).getBooleanValue("success"));
		verify(knowledgeService).editBussinessKnowledge("k1", "Refund rule", "Within 14 days", 1, List.of("Business"), user);
	}

	/** An agent's draft carries only the fields it changes; the save keeps the rest instead of failing on them. */
	@Test
	void anEditWithOnlyTheChangedFieldsKeepsTheEntrysOtherValues() {
		JSONObject ret = controller.editBussinessKnowledge("en",
				new JSONObject().fluentPut("knowledgeID", "k1").fluentPut("knowledgeText", "Within 14 days"));

		assertTrue(ret.getBooleanValue("success"), ret.toString());
		verify(knowledgeService).editBussinessKnowledge("k1", "Refund rule", "Within 14 days", 0, List.of("Business"), user);
	}

	@Test
	void aCreateWithOnlySomeFieldsTakesTheNewEntryDefaults() {
		when(knowledgeService.addBussinessKnowledge("", "Refund rule", "Within 7 days", 1, List.of(), user))
				.thenReturn("knowledge_0b5d");

		JSONObject ret = controller.addBussinessKnowledge("en",
				new JSONObject().fluentPut("knowledgeTitle", "Refund rule").fluentPut("knowledgeText", "Within 7 days"));

		assertTrue(ret.getBooleanValue("success"), ret.toString());
		assertEquals("knowledge_0b5d", ret.getJSONObject("data").getString("id"));
	}

	@Test
	void anEditOfAnEntryThisDomainDoesNotHaveIsRefused() {
		JSONObject ret = controller.editBussinessKnowledge("en",
				new JSONObject().fluentPut("knowledgeID", "missing").fluentPut("knowledgeText", "Within 14 days"));

		assertFalse(ret.getBooleanValue("success"));
		assertEquals("KNOWLEDGE_UNAVAILABLE", ret.getString("code"));
		assertEquals("Business knowledge not found in the current domain", ret.getString("message"));
		verifyNothingSaved();
	}

	@Test
	void deleteRefusesMissingEntryAsOwnerRefusal() {
		doThrow(new OwnerRefusal("KNOWLEDGE_UNAVAILABLE", "Business knowledge not found in the current domain"))
				.when(knowledgeService).delBussinessKnowledge("missing", user);

		JSONObject ret = controller.delBussinessKnowledge("en", new JSONObject().fluentPut("knowledgeID", "missing"));

		assertFalse(ret.getBooleanValue("success"));
		assertEquals("KNOWLEDGE_UNAVAILABLE", ret.getString("code"));
		assertEquals("Business knowledge not found in the current domain", ret.getString("message"));
	}

	@Test
	void unexpectedRuntimeExceptionsAreNotSwallowedByKnowledgeWriteEndpoints() {
		var storageFailure = new IllegalStateException("Storage unavailable");
		when(knowledgeService.addBussinessKnowledge(any(), any(), any(), anyInt(), any(), any())).thenThrow(storageFailure);
		doThrow(storageFailure).when(knowledgeService).editBussinessKnowledge(any(), any(), any(), anyInt(), any(), any());
		doThrow(storageFailure).when(knowledgeService).delBussinessKnowledge(any(), any());

		assertSame(storageFailure, assertThrows(IllegalStateException.class,
				() -> controller.addBussinessKnowledge("en", payload("", "Within 7 days"))));
		assertSame(storageFailure, assertThrows(IllegalStateException.class,
				() -> controller.editBussinessKnowledge("en", payload("k1", "Within 14 days"))));
		assertSame(storageFailure, assertThrows(IllegalStateException.class,
				() -> controller.delBussinessKnowledge("en", new JSONObject().fluentPut("knowledgeID", "k1"))));

		var draftSave = new BusinessKnowledgePanelOperations.SaveCall(
				new BusinessKnowledgePanelOperations.Target("draft", null, null),
				new BusinessKnowledgePanelOperations.Submission(
						Map.of("knowledgeTitle", "Refund rule", "knowledgeText", "Within 7 days", "status", 1, "knowledgeTags", List.of()),
						null));
		assertSame(storageFailure, assertThrows(IllegalStateException.class,
				() -> controller.savePanelKnowledge("en", draftSave)));

		var editSave = new BusinessKnowledgePanelOperations.SaveCall(
				new BusinessKnowledgePanelOperations.Target("object", BussinessKnowledgeForm.OBJECT_TYPE, "k1"),
				new BusinessKnowledgePanelOperations.Submission(
						Map.of("knowledgeText", "Within 14 days"),
						List.of("/knowledgeText")));
		assertSame(storageFailure, assertThrows(IllegalStateException.class,
				() -> controller.savePanelKnowledge("en", editSave)));

		assertSame(storageFailure, assertThrows(IllegalStateException.class,
				() -> controller.approvePanelKnowledge("en", approveCall("k1"))));
	}

	@Test
	void addEditAndPanelSaveRefuseOverlongTitleWithFieldErrorBeforeTouchingStorage() {
		LangService langService = mock(LangService.class);
		when(langService.get("zh-CN", "PanelForm.error.valueTooLong")).thenReturn("最多 {max} 个字符。");
		ReflectionTestUtils.setField(controller, "langService", langService);
		String overlong = "标".repeat(501);

		JSONObject addRet = controller.addBussinessKnowledge("zh-CN",
				payload("", "Within 7 days").fluentPut("knowledgeTitle", overlong));
		assertFalse(addRet.getBooleanValue("success"));
		assertEquals("KNOWLEDGE_TITLE_TOO_LONG", addRet.getString("code"));
		assertEquals("最多 500 个字符。", addRet.getString("message"));
		var addErrors = JSONObject.parseObject(addRet.toJSONString()).getJSONArray("errors");
		assertEquals(1, addErrors.size());
		assertEquals("/knowledgeTitle", addErrors.getJSONObject(0).getString("field"));
		assertEquals("value_too_long", addErrors.getJSONObject(0).getString("code"));
		assertEquals("最多 500 个字符。", addErrors.getJSONObject(0).getString("message"));

		JSONObject editRet = controller.editBussinessKnowledge("zh-CN",
				payload("k1", "Within 7 days").fluentPut("knowledgeTitle", overlong));
		assertFalse(editRet.getBooleanValue("success"));
		assertEquals("KNOWLEDGE_TITLE_TOO_LONG", editRet.getString("code"));
		var editErrors = JSONObject.parseObject(editRet.toJSONString()).getJSONArray("errors");
		assertEquals("/knowledgeTitle", editErrors.getJSONObject(0).getString("field"));

		var panelCall = new BusinessKnowledgePanelOperations.SaveCall(
				new BusinessKnowledgePanelOperations.Target("draft", null, null),
				new BusinessKnowledgePanelOperations.Submission(
						Map.of("knowledgeTitle", overlong, "knowledgeText", "Within 7 days", "status", 1, "knowledgeTags", List.of()),
						List.of("/knowledgeTitle", "/knowledgeText", "/status", "/knowledgeTags")));
		JSONObject panelRet = controller.savePanelKnowledge("zh-CN", panelCall).getBody();
		assertFalse(panelRet.containsKey("success"));
		assertEquals("refusal", panelRet.getString("kind"));
		assertEquals("KNOWLEDGE_TITLE_TOO_LONG", panelRet.getString("code"));
		var panelErrors = JSONObject.parseObject(panelRet.toJSONString()).getJSONArray("errors");
		assertEquals("/knowledgeTitle", panelErrors.getJSONObject(0).getString("field"));
		assertEquals("value_too_long", panelErrors.getJSONObject(0).getString("code"));

		verifyNothingSaved();
	}
}
