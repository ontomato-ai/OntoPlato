package io.ontomato.dataengine.util;

import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DslContractViolationException;
import io.ontomato.dataengine.service.ProgramExecutionException;
import io.ontomato.dataengine.service.ProgramExecutionException.Reason;
import io.ontomato.dataengine.service.SessionCancelledException;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import java.sql.SQLException;
import java.util.Set;
import java.util.regex.Pattern;

/** Error disclosure is decided by exception type and origin, never by message contents. */
public final class ErrorText {
  private ErrorText() {}

  private static final Pattern HINT = Pattern.compile("(?im)^\\h*Hint:.*(?:\\R(?!\\h*[A-Za-z][A-Za-z ]*:).*)*");
  private static final Pattern PYTHON_FRAME = Pattern.compile(
      "(?m)^\\h*File \"([^\"\\r\\n]+)\", line ([0-9]+)(?:, in [^\\r\\n]*)?\\h*\\r?$");
  private static final Pattern PYTHON_EXCEPTION = Pattern.compile("(?m)^([^\\s:]+)(?::[^\\r\\n]*)?\\r?$");
  private static final Set<String> PYTHON_BUILTINS = Set.of(
      "BaseException", "Exception", "BaseExceptionGroup", "ExceptionGroup", "GeneratorExit",
      "KeyboardInterrupt", "SystemExit", "ArithmeticError", "AssertionError", "AttributeError",
      "BufferError", "EOFError", "ImportError", "ModuleNotFoundError", "LookupError", "IndexError",
      "KeyError", "MemoryError", "NameError", "UnboundLocalError", "OSError", "EnvironmentError",
      "IOError", "WindowsError", "BlockingIOError", "ChildProcessError", "ConnectionError",
      "BrokenPipeError", "ConnectionAbortedError", "ConnectionRefusedError", "ConnectionResetError",
      "FileExistsError", "FileNotFoundError", "InterruptedError", "IsADirectoryError",
      "NotADirectoryError", "PermissionError", "ProcessLookupError", "TimeoutError", "ReferenceError",
      "RuntimeError", "NotImplementedError", "RecursionError", "PythonFinalizationError",
      "StopIteration", "StopAsyncIteration", "SyntaxError", "IndentationError", "TabError",
      "SystemError", "TypeError", "ValueError", "UnicodeError", "UnicodeDecodeError",
      "UnicodeEncodeError", "UnicodeTranslateError", "FloatingPointError", "OverflowError",
      "ZeroDivisionError", "Warning", "UserWarning", "DeprecationWarning", "PendingDeprecationWarning",
      "SyntaxWarning", "RuntimeWarning", "FutureWarning", "ImportWarning", "UnicodeWarning",
      "BytesWarning", "ResourceWarning", "EncodingWarning");

  /** The single query error boundary, including internal Python queries and adapter write queries. */
  public static String queryError(Throwable error) {
    for (Throwable current = error; current != null; current = current.getCause()) {
      if (current instanceof DataAdapterUpstreamAuthException auth) return auth.getMessage();
      if (current instanceof DslContractViolationException) return current.getMessage();
      if (current instanceof SQLException sql && sql.getSQLState() != null) {
        if (sql.getSQLState().startsWith("42") && sql.getMessage() != null)
          return HINT.matcher(sql.getMessage()).replaceAll("").strip();
        if (sql.getSQLState().startsWith("22")) return "Data type conversion failed; the value is hidden";
        return "Query execution failed";
      }
    }
    return "Query execution failed";
  }

  /**
   * Preserve only host-owned execution reasons; raw exception messages may contain credentials or
   * stacks.
   */
  public static Reason programFailure(Throwable error) {
    var seen =
        java.util.Collections.newSetFromMap(new java.util.IdentityHashMap<Throwable, Boolean>());
    Reason fallback = Reason.FAILED;
    for (Throwable current = error;
        current != null && seen.add(current);
        current = current.getCause()) {
      if (current instanceof ProgramExecutionException failure) return failure.reason();
      if (current instanceof SessionCancelledException || current instanceof InterruptedException)
        return Reason.CANCELLED;
      if (current instanceof java.net.http.HttpTimeoutException
          || current instanceof java.net.SocketTimeoutException) fallback = Reason.TIMED_OUT;
      else if (current instanceof java.io.IOException && fallback == Reason.FAILED)
        fallback = Reason.RUNTIME_UNAVAILABLE;
      else if (current instanceof AgentHttpException runtime)
        fallback =
            runtime.status() == 401 || runtime.status() == 403
                ? Reason.RUNTIME_AUTHORIZATION_DENIED
                : Reason.RUNTIME_REJECTED;
    }
    return fallback;
  }

  public static String programError(Throwable error, String locale) {
    return programFailure(error).message(locale);
  }

  /**
   * Only a built-in type, one of the files the caller submitted and an integer frame number may come from
   * untrusted stderr. The reported frame is the last one in a submitted file, so a query package names its
   * own file (`calculate.py line 27`) rather than the launcher that runs it.
   */
  public static String pythonError(String stderr, String queryError, java.util.Collection<String> submittedFiles) {
    return pythonError(stderr, queryError, null, submittedFiles, null);
  }

  public static String pythonError(
      String stderr,
      String queryError,
      String egressDenial,
      java.util.Collection<String> submittedFiles, String language) {
    if ((stderr == null || stderr.isBlank())
        && (queryError == null || queryError.isBlank())
        && egressDenial != null
        && !egressDenial.isBlank()) {
      return egressDenial;
    }
    String type = "Exception";
    String file = null;
    Integer line = null;
    if (stderr != null) {
      var frames = PYTHON_FRAME.matcher(stderr);
      while (frames.find()) {
        String submitted = submittedFile(frames.group(1), submittedFiles);
        if (submitted == null) continue;
        try { line = Integer.valueOf(frames.group(2)); file = submitted; }
        catch (NumberFormatException invalid) { line = null; file = null; }
      }
      var exceptions = PYTHON_EXCEPTION.matcher(stderr);
      while (exceptions.find()) type = exceptions.group(1);
      if ("query_runtime.VectorFileTooLarge".equals(type)) return Reason.VECTOR_FILE_TOO_LARGE.message(language);
      if (!PYTHON_BUILTINS.contains(type)) type = "Exception";
    }
    StringBuilder message = new StringBuilder(type + (line == null ? "" : " at " + file + " line " + line));
    if (queryError != null && !queryError.isBlank()) {
      message.append("\nQuery failed: ").append(queryError);
    }
    if (egressDenial != null && !egressDenial.isBlank()) {
      message.append("\n").append(egressDenial);
    }
    return message.toString();
  }

  /** The submitted path a traceback frame points at, shown relative to the query package directory. */
  private static String submittedFile(String framePath, java.util.Collection<String> submittedFiles) {
    String normalized = framePath.replace('\\', '/');
    for (String submitted : submittedFiles)
      if (normalized.equals(submitted) || normalized.endsWith("/" + submitted))
        return submitted.startsWith("package/") ? submitted.substring("package/".length()) : submitted;
    return null;
  }
}
