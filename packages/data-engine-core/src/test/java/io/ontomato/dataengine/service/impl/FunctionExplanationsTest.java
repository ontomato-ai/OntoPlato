package io.ontomato.dataengine.service.impl;

import static java.util.concurrent.TimeUnit.SECONDS;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.FunctionCodeExplanationService;
import io.ontomato.dataengine.service.FunctionCodeExplanationService.ExplainedFunction;
import io.ontomato.dataengine.service.FunctionExplanationStatus;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.OwnerRefusal;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import org.junit.jupiter.api.Test;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;

/** A step that needs a code explanation prepares it: ready, joined, generated now, or failed with the reason. */
class FunctionExplanationsTest {
  private static final List<FunctionFile> FILES =
      List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint('ok')"));
  private static final JSONArray SEGMENTS = JSONArray.of(JSONObject.of("id", "s1", "file", "main.py",
      "kind", "CREATE_OBJECT", "class", "Order", "title", "Create order", "codeRange", JSONObject.of("start", 1, "end", 2)));

  private final FunctionDao functions = mock(FunctionDao.class);
  private final FunctionCodeExplanationService generator = mock(FunctionCodeExplanationService.class);
  private final FunctionExplanationStatus runs = new FunctionExplanationStatus();
  private final FunctionExplanations explanations = new FunctionExplanations(functions, generator, runs, transactions());

  @Test
  void aReadyExplanationIsUsedWithoutCallingTheModel() {
    Function ready = stored();
    ready.setCodeSegments(SEGMENTS);
    ready.setCodeHash(FunctionPackage.hash(FILES));
    ready.setExplanationVersion(Function.EXPLANATION_VERSION);

    explanations.ensure(ready, "en");

    verifyNoInteractions(generator, functions);
  }

  @Test
  void aMissingExplanationIsGeneratedNowAndWrittenWhileTheStoredFilesMatch() throws Exception {
    Function function = stored();
    when(functions.queryById("f1")).thenReturn(stored());
    when(generator.explainFunction(function, "en")).thenReturn(explained());

    explanations.ensure(function, "en");

    assertTrue(FunctionPackage.isExplanationReady(function));
    assertEquals(SEGMENTS, function.getCodeSegments());
    verify(functions).updateExplanation(eq("f1"), eq("domain-a"), eq(SEGMENTS), isNull(), isNull(),
        eq(",Order,"), eq(FunctionPackage.hash(FILES)), eq(Function.EXPLANATION_VERSION));
  }

  @Test
  void aReadyExplanationOfTheSameFilesInTheDomainIsReusedWithoutTheModel() throws Exception {
    Function function = stored();
    when(functions.queryById("f1")).thenReturn(stored());
    when(generator.findReusableExplanation("domain-a", Function.OPERATION_WRITE, FILES, null)).thenReturn(explained());

    explanations.ensure(function, "en");

    assertTrue(FunctionPackage.isExplanationReady(function));
    verify(generator, never()).explainFunction(any(), anyString());
    verify(functions).updateExplanation(eq("f1"), eq("domain-a"), eq(SEGMENTS), isNull(), isNull(),
        eq(",Order,"), eq(FunctionPackage.hash(FILES)), eq(Function.EXPLANATION_VERSION));
  }

  @Test
  void anExplanationOfFilesChangedMeanwhileServesTheStepButIsNotWritten() throws Exception {
    Function function = stored();
    Function edited = stored();
    edited.setFiles(List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint('edited')")));
    when(functions.queryById("f1")).thenReturn(edited);
    when(generator.explainFunction(function, "en")).thenReturn(explained());

    explanations.ensure(function, "en");

    assertTrue(FunctionPackage.isExplanationReady(function));
    verify(functions, never()).updateExplanation(any(), any(), any(), any(), any(), any(), any(), any());
  }

  @Test
  void aStepJoinsTheRunInFlightInsteadOfCallingTheModelAgain() throws Exception {
    when(functions.queryById("f1")).thenReturn(stored());
    var release = new CountDownLatch(1);
    when(generator.explainFunction(any(), eq("en"))).thenAnswer(call -> {
      assertTrue(release.await(5, SECONDS));
      return explained();
    });
    Function saved = stored();
    explanations.schedule(saved, "en");
    assertTrue(runs.isRunning(saved));

    Function step = stored();
    var waiting = new Thread(() -> explanations.ensure(step, "en"));
    waiting.start();
    long deadline = System.nanoTime() + SECONDS.toNanos(5);
    while (waiting.getState() != Thread.State.WAITING && System.nanoTime() < deadline) Thread.onSpinWait();
    assertEquals(Thread.State.WAITING, waiting.getState());
    release.countDown();
    waiting.join(SECONDS.toMillis(5));

    assertTrue(FunctionPackage.isExplanationReady(step));
    verify(generator, times(1)).explainFunction(any(), eq("en"));
  }

  @Test
  void anExplanationThatCannotBeProducedFailsTheStepWithItsReasonAndRecordsIt() throws Exception {
    Function function = stored();
    when(functions.queryById("f1")).thenReturn(stored());
    when(generator.explainFunction(function, "en")).thenThrow(
        new OwnerRefusal("FUNCTION_EXPLANATION_OUTPUT_INVALID", "The explanation names no output columns"));

    OwnerRefusal refused = assertThrows(OwnerRefusal.class, () -> explanations.ensure(function, "en"));

    assertEquals("FUNCTION_EXPLANATION_FAILED", refused.code());
    assertEquals("Code explanation failed: The explanation names no output columns", refused.getMessage());
    assertFalse(FunctionPackage.isExplanationReady(function));
    verify(functions).updateExplanationError("f1", "domain-a", "The explanation names no output columns");
  }

  @Test
  void aResultThatLeavesTheFunctionUnexplainedFailsTheStepWithWhatIsMissing() throws Exception {
    Function function = stored();
    when(functions.queryById("f1")).thenReturn(stored());
    when(generator.explainFunction(function, "en")).thenReturn(new ExplainedFunction(null, null, null, null,
        FunctionPackage.hash(FILES), Function.EXPLANATION_VERSION));

    OwnerRefusal refused = assertThrows(OwnerRefusal.class, () -> explanations.ensure(function, "en"));

    assertEquals("FUNCTION_EXPLANATION_FAILED", refused.code());
    assertEquals("Code explanation failed: The explanation has no code segments", refused.getMessage());
    verify(functions).updateExplanationError("f1", "domain-a", "The explanation has no code segments");
    verify(functions, never()).updateExplanation(any(), any(), any(), any(), any(), any(), any(), any());
  }

  @Test
  void aBackgroundRunAfterASaveRecordsWhyItFailed() throws Exception {
    Function saved = stored();
    when(functions.queryById("f1")).thenReturn(stored());
    var recorded = new CountDownLatch(1);
    when(functions.updateExplanationError(eq("f1"), eq("domain-a"), anyString())).thenAnswer(call -> {
      recorded.countDown();
      return 1;
    });
    when(generator.explainFunction(any(), eq("en"))).thenThrow(new IllegalStateException("Upstream gateway returned 504"));

    explanations.schedule(saved, "en");

    assertTrue(recorded.await(5, SECONDS));
    verify(functions).updateExplanationError("f1", "domain-a", "Upstream gateway returned 504");
  }

  private static Function stored() {
    Function function = new Function();
    function.setId("f1");
    function.setDomainId("domain-a");
    function.setOperation(Function.OPERATION_WRITE);
    function.setFiles(FILES);
    function.setParameters(List.of());
    return function;
  }

  private static ExplainedFunction explained() {
    return new ExplainedFunction(null, SEGMENTS, null, null, FunctionPackage.hash(FILES), Function.EXPLANATION_VERSION);
  }

  private static PlatformTransactionManager transactions() {
    PlatformTransactionManager transactions = mock(PlatformTransactionManager.class);
    when(transactions.getTransaction(any())).thenAnswer(call -> new SimpleTransactionStatus());
    return transactions;
  }
}
