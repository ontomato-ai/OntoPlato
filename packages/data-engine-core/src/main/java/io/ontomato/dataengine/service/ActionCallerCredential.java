package io.ontomato.dataengine.service;

/**
 * The verified credential that invoked an Action. Exactly one credential kind may be present:
 * interactive callers carry a login token and background callers carry an API key.
 */
public record ActionCallerCredential(String token, String apiKey) {
  private static final ActionCallerCredential NONE = new ActionCallerCredential(null, null);

  public ActionCallerCredential {
    token = normalize(token);
    apiKey = normalize(apiKey);
    if (token != null && apiKey != null)
      throw new IllegalArgumentException("An Action caller carries either a token or an API key, not both");
  }

  public static ActionCallerCredential none() {
    return NONE;
  }

  public static ActionCallerCredential ofToken(String token) {
    return new ActionCallerCredential(token, null);
  }

  public static ActionCallerCredential ofApiKey(String apiKey) {
    return new ActionCallerCredential(null, apiKey);
  }

  public boolean present() {
    return token != null || apiKey != null;
  }

  private static String normalize(String value) {
    if (value == null) return null;
    String normalized = value.trim();
    return normalized.isEmpty() ? null : normalized;
  }

  @Override
  public String toString() {
    return "ActionCallerCredential[token=" + (token != null) + ", apiKey=" + (apiKey != null) + "]";
  }
}
