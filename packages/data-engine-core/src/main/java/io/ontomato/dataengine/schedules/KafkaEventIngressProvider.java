package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.text;

import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.bean.trigger.Trigger;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.atomic.AtomicBoolean;
import lombok.extern.slf4j.Slf4j;
import org.apache.kafka.clients.CommonClientConfigs;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.consumer.OffsetAndMetadata;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.config.SaslConfigs;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.springframework.stereotype.Component;

@Slf4j
@Component
class KafkaEventIngressProvider implements EventIngressProvider {
  @Override
  public String kind() { return "kafka"; }

  @Override
  public EventIngressSession open(Trigger trigger, JsonNode ingress, EventDelivery delivery) {
    var consumer = new KafkaConsumer<String, String>(properties(trigger, ingress));
    var session = new Session(trigger, ingress, delivery, consumer);
    session.start();
    return session;
  }

  private static Properties properties(Trigger trigger, JsonNode ingress) {
    var properties = new Properties();
    properties.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, text(ingress, "bootstrapServers"));
    properties.put(ConsumerConfig.GROUP_ID_CONFIG, text(ingress, "consumerGroup"));
    properties.put(ConsumerConfig.CLIENT_ID_CONFIG, "ontomato-trigger-" + trigger.id());
    properties.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
    properties.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "latest");
    properties.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
    properties.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
    String protocol = ScheduleJson.optionalText(ingress, "securityProtocol");
    if (protocol != null) properties.put(CommonClientConfigs.SECURITY_PROTOCOL_CONFIG, protocol);
    String mechanism = ScheduleJson.optionalText(ingress, "saslMechanism");
    if (mechanism != null) {
      properties.put(SaslConfigs.SASL_MECHANISM, mechanism);
      String username = ScheduleJson.optionalText(ingress, "username");
      String password = ScheduleJson.optionalText(ingress, "password");
      if (username != null && password != null) {
        String module = switch (mechanism) {
          case "SCRAM-SHA-256" -> "org.apache.kafka.common.security.scram.ScramLoginModule";
          case "SCRAM-SHA-512" -> "org.apache.kafka.common.security.scram.ScramLoginModule";
          default -> "org.apache.kafka.common.security.plain.PlainLoginModule";
        };
        properties.put(SaslConfigs.SASL_JAAS_CONFIG,
            module + " required username=\"" + jaas(username) + "\" password=\"" + jaas(password) + "\";");
      }
    }
    return properties;
  }

  private static String jaas(String value) {
    return value.replace("\\", "\\\\").replace("\"", "\\\"");
  }

  private static final class Session implements EventIngressSession {
    private final Trigger trigger;
    private final JsonNode ingress;
    private final EventDelivery delivery;
    private final KafkaConsumer<String, String> consumer;
    private final AtomicBoolean closed = new AtomicBoolean();
    private final Thread worker;
    private final String fingerprint;

    private Session(Trigger trigger, JsonNode ingress, EventDelivery delivery, KafkaConsumer<String, String> consumer) {
      this.trigger = trigger;
      this.ingress = ingress.deepCopy();
      this.delivery = delivery;
      this.consumer = consumer;
      this.fingerprint = trigger.revision() + ":" + ingress;
      this.worker = Thread.ofPlatform().name("kafka-trigger-" + trigger.id()).daemon(true).unstarted(this::run);
    }

    void start() { worker.start(); }

    @Override
    public String fingerprint() { return fingerprint; }

    private void run() {
      consumer.subscribe(List.of(text(ingress, "topic")));
      while (!closed.get()) {
        try {
          var records = consumer.poll(Duration.ofSeconds(1));
          for (var record : records) {
            boolean acknowledged;
            try {
              delivery.accept(EventIngressSupport.parse(record.value() == null
                  ? new byte[0] : record.value().getBytes(java.nio.charset.StandardCharsets.UTF_8)));
              acknowledged = true;
            } catch (Exception error) {
              acknowledged = EventIngressSupport.permanent(error);
              if (!acknowledged) {
                consumer.seek(new TopicPartition(record.topic(), record.partition()), record.offset());
                log.warn("Kafka trigger {} delivery deferred at {}-{}:{}: {}", trigger.id(), record.topic(),
                    record.partition(), record.offset(), error.getMessage());
                sleepBeforeRetry();
                break;
              }
              log.warn("Kafka trigger {} rejected message at {}-{}:{}: {}", trigger.id(), record.topic(),
                  record.partition(), record.offset(), error.getMessage());
            }
            if (acknowledged) {
              consumer.commitSync(Map.of(
                  new TopicPartition(record.topic(), record.partition()),
                  new OffsetAndMetadata(record.offset() + 1)));
            }
          }
        } catch (org.apache.kafka.common.errors.WakeupException stopped) {
          if (!closed.get()) log.warn("Kafka trigger {} consumer woke unexpectedly", trigger.id());
        } catch (Exception unavailable) {
          if (!closed.get()) {
            log.warn("Kafka trigger {} consumer failed: {}", trigger.id(), unavailable.getMessage());
            sleepBeforeRetry();
          }
        }
      }
      consumer.close(Duration.ofSeconds(5));
    }

    private void sleepBeforeRetry() {
      try {
        Thread.sleep(1_000);
      } catch (InterruptedException interrupted) {
        Thread.currentThread().interrupt();
      }
    }

    @Override
    public void close() {
      if (!closed.compareAndSet(false, true)) return;
      consumer.wakeup();
      try {
        worker.join(6_000);
      } catch (InterruptedException interrupted) {
        Thread.currentThread().interrupt();
      }
    }
  }
}
