package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.core.bean.User;
import java.util.List;
import java.util.function.Consumer;

/**
 * Function-owned repeatable batch re-explanation management operation.
 * Used both by 128 dev data migration and by 4.1.9 -> 5.0 post-upgrade explanation backfill.
 */
public interface FunctionReExplainJobService {
  JSONObject start(List<String> ids, boolean missingOnly, User user, String lang);

  default JSONObject startAuthorized(
      List<String> ids, boolean missingOnly, User user, String lang, Consumer<Function> authorizeEdit) {
    return start(ids, missingOnly, user, lang);
  }

  JSONObject status(String jobId, User user);

  JSONObject latest(User user);

  List<JSONObject> startBackfill(List<String> domains, String actorId, String actorName, String lang);

  JSONObject backfillStatus(String jobId, String actorId);

  /** Interrupt and cancel any queued or running re-explanation jobs for a domain being deleted. */
  default void cancelDomain(String domainId) {}
}
