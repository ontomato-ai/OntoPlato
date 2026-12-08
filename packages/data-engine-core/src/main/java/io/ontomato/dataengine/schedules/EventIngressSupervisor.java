package io.ontomato.dataengine.schedules;

import jakarta.annotation.PreDestroy;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

/** Reconciles the broker consumers required by active MQ-backed event triggers. */
@Slf4j
@Service
class EventIngressSupervisor {
  private record Active(EventIngressProvider.EventIngressSession session, String fingerprint) {}
  private final TaskStore store;
  private final PlatformTasks tasks;
  private final TriggerSourceSecrets secrets;
  private final Map<String, EventIngressProvider> providers;
  private final Map<String, Active> active = new HashMap<>();

  EventIngressSupervisor(TaskStore store, PlatformTasks tasks, TriggerSourceSecrets secrets,
      List<EventIngressProvider> providers) {
    this.store = store;
    this.tasks = tasks;
    this.secrets = secrets;
    this.providers = providers.stream().collect(java.util.stream.Collectors.toUnmodifiableMap(
        EventIngressProvider::kind, provider -> provider));
  }

  @Scheduled(fixedDelay = 3_000)
  synchronized void reconcile() {
    var desired = new HashMap<String, Active>();
    for (var trigger : store.messageIngressTriggers()) {
      var ingress = secrets.ingressWithSecrets(trigger);
      String kind = ingress.path("kind").asText();
      var provider = providers.get(kind);
      if (provider == null) {
        log.warn("Trigger {} uses unavailable event ingress {}", trigger.id(), kind);
        continue;
      }
      String fingerprint = trigger.revision() + ":" + ingress;
      var current = active.get(trigger.id());
      if (current != null && current.fingerprint().equals(fingerprint)) {
        desired.put(trigger.id(), current);
        continue;
      }
      if (current != null) current.session().close();
      try {
        var session = provider.open(trigger, ingress,
            event -> tasks.eventFromIngress(trigger.id(), event));
        desired.put(trigger.id(), new Active(session, session.fingerprint()));
      } catch (Exception unavailable) {
        log.warn("Trigger {} ingress {} could not start: {}", trigger.id(), kind, unavailable.getMessage());
      }
    }
    for (var entry : active.entrySet())
      if (!desired.containsKey(entry.getKey())) entry.getValue().session().close();
    active.clear();
    active.putAll(desired);
  }

  @PreDestroy
  synchronized void stop() {
    active.values().forEach(entry -> entry.session().close());
    active.clear();
  }
}
