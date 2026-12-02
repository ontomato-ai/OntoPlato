package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.PythonAuthority;
import io.ontomato.dataengine.service.PythonExecuteService;
import io.ontomato.dataengine.service.ABCProgramService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

class WriteClassScopeTest {
  @Test
  void writeScopeComesSolelyFromReadyExplanationAndIgnoresParametersAndReturnDef() {
    var function = writeFunction();
    assertEquals(List.of("expense_result"), ABCProgramServiceImpl.writeClassScope(function));

    // Unready explanation fails closed even when parameter and returnDef classNames are set.
    function.setCodeHash("stale-hash");
    assertEquals(List.of(), ABCProgramServiceImpl.writeClassScope(function));
  }

  @Test
  void frozenWriteClassesTakePrecedenceOverLaterReExplanation() {
    var function = writeFunction();
    function.setFrozenWriteClasses(List.of("locked_class"));
    assertEquals(List.of("locked_class"), ABCProgramServiceImpl.writeClassScope(function));

    // Explicit empty frozen list stays empty even if explanation lists classes.
    function.setFrozenWriteClasses(List.of());
    assertEquals(List.of(), ABCProgramServiceImpl.writeClassScope(function));
  }

  @Test
  void aWriteFunctionWithoutExplanationHasAnEmptyScope() {
    var function = new Function();
    function.setOperation(Function.OPERATION_WRITE);
    assertEquals(List.of(), ABCProgramServiceImpl.writeClassScope(function));
  }

  @Test
  void theGrantCarriesOnlyExplainedOrFrozenWriteClasses() throws Exception {
    var authority = new AtomicReference<PythonAuthority>();
    var python = mock(PythonExecuteService.class);
    when(python.executeFiles(anyString(), any(), anyInt(), anyString(), any(), any()))
        .thenAnswer(
            call -> {
              authority.set(call.getArgument(4));
              var result = new PythonExecuteResult();
              result.setResult("{\"answer\":{}}");
              return result;
            });
    var service = new ABCProgramServiceImpl();
    ReflectionTestUtils.setField(service, "pythonExecuteService", python);

    service.execute(
        "run", writeFunction(), "user", new UserDataPermission(), null, "en", 1, "domain");

    assertEquals(List.of("expense_result"), authority.get().writeClassNames());
    assertEquals(ExecutionTarget.ClassScopeMode.CALLER, authority.get().classScopeMode());
    assertEquals(List.of(), authority.get().classNames());
  }

  @Test
  void theExecutionContextCarriesTheCallerTokenToTheRuntimeAuthority() throws Exception {
    var authority = new AtomicReference<PythonAuthority>();
    var python = mock(PythonExecuteService.class);
    when(python.executeFiles(anyString(), any(), anyInt(), anyString(), any(), any()))
        .thenAnswer(call -> {
          authority.set(call.getArgument(4));
          var result = new PythonExecuteResult();
          result.setResult("{\"answer\":{}}");
          return result;
        });
    var service = new ABCProgramServiceImpl();
    ReflectionTestUtils.setField(service, "pythonExecuteService", python);

    service.execute(
        "run", writeFunction(), "user", new UserDataPermission(), null, "en", 1, "domain",
        new ABCProgramService.ExecutionContext(null, null, ExecutionTarget.LIVE, null, "caller-token"));

    assertEquals("caller-token", authority.get().callerToken());
  }

  private static Function writeFunction() {
    var years = new Parameter();
    years.setName("years");
    years.setType(Parameter.TYPE_STRING);
    years.setClassNames(List.of("monthly_expense_stat"));
    var returnDef = new ReturnDef();
    returnDef.setClassNames(List.of("ignored_manual_return_class"));
    var files = List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint('x')"));
    var function = new Function();
    function.setOperation(Function.OPERATION_WRITE);
    function.setDomainId("domain");
    function.setParameters(List.of(years));
    function.setReturnDef(returnDef);
    function.setFiles(files);
    function.setCodeSegments(JSONArray.of(JSONObject.of(
        "id", "s1", "file", "main.py", "kind", "UPDATE_OBJECT", "title", "Update expense result",
        "class", "expense_result", "codeRange", JSONObject.of("start", 1, "end", 2))));
    function.setCodeHash(FunctionPackage.hash(files));
    function.setExplanationVersion(Function.EXPLANATION_VERSION);
    return function;
  }
}
