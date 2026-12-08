package io.ontomato.dataengine.service.impl;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.FunctionCodeExplanationService;
import io.ontomato.dataengine.service.FunctionCodeExplanationService.ExplainedFunction;
import io.ontomato.dataengine.service.FunctionDefinitionWriter;
import io.ontomato.dataengine.service.FunctionExplanationStatus;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import java.util.concurrent.CompletableFuture;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Single entry for a function's code explanation. Every step that needs one (sandbox trial, publish)
 * calls {@link #ensure} before any transaction it opens; a save schedules the same work in the background
 * so it is usually ready first. A ready explanation is used as is (including a ready explanation of the
 * same files in the domain), a run in flight for the same files is joined, otherwise the explanation is
 * generated on the spot. The outcome is written to the stored function while its files still match: the
 * explanation, or the reason it could not be produced as its explanation error.
 */
@Slf4j
@Service
public class FunctionExplanations {
  private final FunctionDao functions;
  private final FunctionCodeExplanationService explanations;
  private final FunctionExplanationStatus runs;
  private final TransactionTemplate transaction;

  public FunctionExplanations(FunctionDao functions, FunctionCodeExplanationService explanations,
      FunctionExplanationStatus runs, PlatformTransactionManager transactionManager) {
    this.functions = functions;
    this.explanations = explanations;
    this.runs = runs;
    this.transaction = new TransactionTemplate(transactionManager);
  }

  /**
   * Makes {@code function} carry a ready explanation of its current files, or refuses the step with
   * {@code FUNCTION_EXPLANATION_FAILED} and the reason the explanation could not be produced.
   */
  public void ensure(Function function, String lang) {
    if (FunctionPackage.isExplanationReady(function)) return;
    var reusable = explanations.findReusableExplanation(
        function.getDomainId(), function.getOperation(), function.getFiles(), null);
    String failure = settle(function, reusable != null ? CompletableFuture.completedFuture(reusable)
        : runs.run(function, () -> explanations.explainFunction(function, lang)));
    if (failure != null) throw new OwnerRefusal("FUNCTION_EXPLANATION_FAILED", "Code explanation failed: " + failure);
  }

  /** Starts explaining a saved function once its save commits, so a later step usually finds it ready. */
  public void schedule(Function saved, String lang) {
    if (FunctionPackage.isExplanationReady(saved)) return;
    if (TransactionSynchronizationManager.isSynchronizationActive()) {
      TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
        @Override
        public void afterCommit() {
          start(saved, lang);
        }
      });
    } else {
      start(saved, lang);
    }
  }

  private void start(Function saved, String lang) {
    // The background works on its own copy: the saved function is still on its way back to the caller.
    Function function = JSON.parseObject(JSON.toJSONString(saved, JSONWriter.Feature.WriteMapNullValue), Function.class);
    var run = runs.run(function, () -> explanations.explainFunction(function, lang));
    Thread.startVirtualThread(() -> settle(function, run));
  }

  /**
   * Applies the run's explanation and writes it, or records and returns why no usable explanation came
   * out of the run: a failed generation, or a result that still leaves the function unexplained.
   */
  private String settle(Function function, CompletableFuture<ExplainedFunction> run) {
    String failure;
    try {
      apply(function, FunctionExplanationStatus.await(run));
      failure = FunctionPackage.explanationGap(function);
    } catch (Exception error) {
      log.warn("Could not explain function {}", function.getId(), error);
      failure = FunctionExplanationStatus.summarizeError(error);
    }
    String reason = failure;
    if (reason == null) transaction.executeWithoutResult(status -> write(function));
    else transaction.executeWithoutResult(status -> recordFailure(function, reason));
    return reason;
  }

  private static void apply(Function function, ExplainedFunction explained) {
    function.setCodeSegments(explained.codeSegments());
    function.setBusinessMeaning(explained.businessMeaning());
    function.setCodeHash(explained.codeHash());
    function.setExplanationVersion(explained.explanationVersion());
    function.setExplanationError(null);
    if (!Function.OPERATION_READ.equals(function.getOperation())) return;
    JSONObject graph = explained.sourceAnalysis();
    var returns = function.getReturnDef();
    if (returns != null) FunctionPackage.applyLabels(graph, returns.getColumnLabels());
    FunctionDefinitionWriter.applyReadSourceAnalysis(function, graph);
  }

  private void write(Function function) {
    functions.lock(function.getId());
    Function current = functions.queryById(function.getId());
    if (current == null || !function.getCodeHash().equals(FunctionPackage.hash(current.getFiles()))
        || FunctionPackage.isExplanationReady(current)) return;
    functions.updateExplanation(function.getId(), function.getDomainId(), function.getCodeSegments(),
        function.getBusinessMeaning(), function.getReturnDef(), FunctionDao.buildClassNamesStr(function),
        function.getCodeHash(), function.getExplanationVersion());
  }

  private void recordFailure(Function function, String reason) {
    functions.lock(function.getId());
    Function current = functions.queryById(function.getId());
    if (current == null || !FunctionPackage.hash(function.getFiles()).equals(FunctionPackage.hash(current.getFiles()))
        || FunctionPackage.isExplanationReady(current)) return;
    functions.updateExplanationError(function.getId(), function.getDomainId(), reason);
  }

  /**
   * Asynchronously backfill code segments for an already-ready adopted read function whose
   * sourceAnalysis was reused from server execution evidence. Never modifies sourceAnalysis.
   */
  void scheduleSegmentsBackfill(Function ready, Owner owner, String lang) {
    if (ready == null || ready.getId() == null
        || (ready.getCodeSegments() != null && !ready.getCodeSegments().isEmpty())
        || FunctionPackage.isPureDsl(ready.getFiles(), ready.getParameters())) return;
    String expectedHash = FunctionPackage.hash(ready.getFiles());
    if (TransactionSynchronizationManager.isSynchronizationActive()) {
      TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
        @Override
        public void afterCommit() {
          startSegmentsBackfill(ready, expectedHash, owner, lang);
        }
      });
    } else {
      startSegmentsBackfill(ready, expectedHash, owner, lang);
    }
  }

  private void startSegmentsBackfill(Function ready, String expectedHash, Owner owner, String lang) {
    Thread.startVirtualThread(() -> {
      try {
        var explained = explanations.explainFunction(ready, lang);
        if (explained.codeSegments() == null || explained.codeSegments().isEmpty()) return;
        transaction.executeWithoutResult(status -> writeSegmentsOnly(ready, expectedHash, owner, explained));
      } catch (Exception error) {
        log.warn("Could not backfill code segments for function {}", ready.getId(), error);
      }
    });
  }

  private void writeSegmentsOnly(Function ready, String expectedHash, Owner owner, ExplainedFunction explained) {
    String id = ready.getId();
    String domain = owner.domainId();
    functions.lock(id);
    Function current = functions.queryById(id);
    if (current == null || !domain.equals(current.getDomainId())
        || !expectedHash.equals(FunctionPackage.hash(current.getFiles()))
        || !expectedHash.equals(explained.codeHash())
        || (current.getCodeSegments() != null && !current.getCodeSegments().isEmpty())) return;
    functions.updateCodeSegmentsOnly(id, domain, expectedHash, explained.codeSegments());
  }
}
