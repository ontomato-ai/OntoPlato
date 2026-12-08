package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.text;

import com.fasterxml.jackson.databind.JsonNode;
import com.rabbitmq.client.ConnectionFactory;
import io.ontomato.dataengine.bean.trigger.Trigger;
import java.util.concurrent.atomic.AtomicBoolean;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;

@Slf4j
@Component
class RabbitMqEventIngressProvider implements EventIngressProvider {
  @Override
  public String kind() { return "rabbitmq"; }

  @Override
  public EventIngressSession open(Trigger trigger, JsonNode ingress, EventDelivery delivery) {
    try {
      var factory = factory(ingress);
      var connection = factory.newConnection("ontomato-trigger-" + trigger.id());
      var channel = connection.createChannel();
      int concurrency = ingress.path("maxConcurrency").asInt(trigger.definition().source().maxConcurrency() == null
          ? 1 : trigger.definition().source().maxConcurrency());
      channel.basicQos(Math.max(1, concurrency));
      String queue = text(ingress, "queue");
      if (ingress.path("declareQueue").asBoolean(false))
        channel.queueDeclare(queue, true, false, false, null);
      var session = new Session(trigger, ingress, delivery, connection, channel);
      channel.basicConsume(queue, false, session::receive, session::cancelled);
      return session;
    } catch (Exception unavailable) {
      throw new IllegalStateException("RabbitMQ ingress could not start: " + unavailable.getMessage(), unavailable);
    }
  }

  private static ConnectionFactory factory(JsonNode ingress) throws Exception {
    var factory = new ConnectionFactory();
    factory.setAutomaticRecoveryEnabled(true);
    factory.setNetworkRecoveryInterval(2_000);
    String uri = ScheduleJson.optionalText(ingress, "uri");
    if (uri != null) {
      factory.setUri(uri);
    } else {
      factory.setHost(text(ingress, "host"));
      if (ingress.has("port")) factory.setPort(ingress.path("port").asInt());
      String vhost = ScheduleJson.optionalText(ingress, "vhost");
      if (vhost != null) factory.setVirtualHost(vhost);
    }
    String username = ScheduleJson.optionalText(ingress, "username");
    String password = ScheduleJson.optionalText(ingress, "password");
    if (username != null) factory.setUsername(username);
    if (password != null) factory.setPassword(password);
    return factory;
  }

  private static final class Session implements EventIngressSession {
    private final Trigger trigger;
    private final JsonNode ingress;
    private final EventDelivery delivery;
    private final com.rabbitmq.client.Connection connection;
    private final com.rabbitmq.client.Channel channel;
    private final AtomicBoolean closed = new AtomicBoolean();
    private final String fingerprint;

    private Session(Trigger trigger, JsonNode ingress, EventDelivery delivery,
        com.rabbitmq.client.Connection connection, com.rabbitmq.client.Channel channel) {
      this.trigger = trigger;
      this.ingress = ingress.deepCopy();
      this.delivery = delivery;
      this.connection = connection;
      this.channel = channel;
      this.fingerprint = trigger.revision() + ":" + ingress;
    }

    private void receive(String consumerTag, com.rabbitmq.client.Delivery message) {
      if (closed.get()) return;
      try {
        delivery.accept(EventIngressSupport.parse(message.getBody()));
        channel.basicAck(message.getEnvelope().getDeliveryTag(), false);
      } catch (Exception error) {
        if (EventIngressSupport.permanent(error)) {
          safeNack(message, false);
          log.warn("RabbitMQ trigger {} rejected message: {}", trigger.id(), error.getMessage());
        } else {
          safeNack(message, true);
          log.warn("RabbitMQ trigger {} delivery deferred: {}", trigger.id(), error.getMessage());
          sleepBeforeRetry();
        }
      }
    }

    private void cancelled(String consumerTag) {
      if (!closed.get()) log.warn("RabbitMQ trigger {} consumer was cancelled", trigger.id());
    }

    private void safeNack(com.rabbitmq.client.Delivery message, boolean requeue) {
      try {
        channel.basicNack(message.getEnvelope().getDeliveryTag(), false, requeue);
      } catch (Exception failed) {
        log.warn("RabbitMQ trigger {} could not nack delivery: {}", trigger.id(), failed.getMessage());
      }
    }

    private void sleepBeforeRetry() {
      try {
        Thread.sleep(1_000);
      } catch (InterruptedException interrupted) {
        Thread.currentThread().interrupt();
      }
    }

    @Override
    public String fingerprint() { return fingerprint; }

    @Override
    public void close() {
      if (!closed.compareAndSet(false, true)) return;
      try {
        channel.close();
      } catch (Exception ignored) {
        // Closing the connection below is the authoritative stop.
      }
      try {
        connection.close();
      } catch (Exception ignored) {
        // Recovery may already have closed the connection.
      }
    }
  }
}
