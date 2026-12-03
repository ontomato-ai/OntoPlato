package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.text;

import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.bean.trigger.Trigger;
import jakarta.jms.BytesMessage;
import jakarta.jms.Message;
import jakarta.jms.Session;
import jakarta.jms.TextMessage;
import java.util.concurrent.atomic.AtomicBoolean;
import lombok.extern.slf4j.Slf4j;
import org.apache.activemq.ActiveMQConnectionFactory;
import org.springframework.stereotype.Component;

@Slf4j
@Component
class ActiveMqEventIngressProvider implements EventIngressProvider {
  @Override
  public String kind() { return "activemq"; }

  @Override
  public EventIngressSession open(Trigger trigger, JsonNode ingress, EventDelivery delivery) {
    try {
      var factory = new ActiveMQConnectionFactory(text(ingress, "brokerUrl"));
      String username = ScheduleJson.optionalText(ingress, "username");
      String password = ScheduleJson.optionalText(ingress, "password");
      var connection = username == null ? factory.createConnection() : factory.createConnection(username, password);
      connection.setClientID("ontomato-trigger-" + trigger.id());
      var session = connection.createSession(false, Session.CLIENT_ACKNOWLEDGE);
      var consumer = session.createConsumer(session.createQueue(text(ingress, "queue")));
      var result = new SessionImpl(trigger, ingress, delivery, connection, session, consumer);
      consumer.setMessageListener(result::receive);
      connection.start();
      return result;
    } catch (Exception unavailable) {
      throw new IllegalStateException("ActiveMQ ingress could not start: " + unavailable.getMessage(), unavailable);
    }
  }

  private static final class SessionImpl implements EventIngressSession {
    private final Trigger trigger;
    private final JsonNode ingress;
    private final EventDelivery delivery;
    private final jakarta.jms.Connection connection;
    private final Session session;
    private final jakarta.jms.MessageConsumer consumer;
    private final AtomicBoolean closed = new AtomicBoolean();
    private final String fingerprint;

    private SessionImpl(Trigger trigger, JsonNode ingress, EventDelivery delivery,
        jakarta.jms.Connection connection, Session session,
        jakarta.jms.MessageConsumer consumer) {
      this.trigger = trigger;
      this.ingress = ingress.deepCopy();
      this.delivery = delivery;
      this.connection = connection;
      this.session = session;
      this.consumer = consumer;
      this.fingerprint = trigger.revision() + ":" + ingress;
    }

    private void receive(Message message) {
      if (closed.get()) return;
      try {
        delivery.accept(EventIngressSupport.parse(body(message)));
        message.acknowledge();
      } catch (Exception error) {
        if (EventIngressSupport.permanent(error)) {
          try {
            message.acknowledge();
          } catch (Exception ignored) {
            // The session recovery below remains the fallback.
          }
          log.warn("ActiveMQ trigger {} rejected message: {}", trigger.id(), error.getMessage());
        } else {
          log.warn("ActiveMQ trigger {} delivery deferred: {}", trigger.id(), error.getMessage());
          try {
            session.recover();
          } catch (Exception failed) {
            log.warn("ActiveMQ trigger {} recover failed: {}", trigger.id(), failed.getMessage());
          }
          sleepBeforeRetry();
        }
      }
    }

    private static byte[] body(Message message) throws Exception {
      if (message instanceof TextMessage text) return text.getText().getBytes(java.nio.charset.StandardCharsets.UTF_8);
      if (message instanceof BytesMessage bytes) {
        long length = bytes.getBodyLength();
        if (length > Integer.MAX_VALUE) throw new IllegalArgumentException("ActiveMQ message is too large");
        byte[] value = new byte[(int) length];
        bytes.readBytes(value);
        return value;
      }
      throw new IllegalArgumentException("ActiveMQ message must be text or bytes");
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
        consumer.close();
      } catch (Exception ignored) {
        // Closing the connection below is authoritative.
      }
      try {
        session.close();
      } catch (Exception ignored) {
        // Closing the connection below is authoritative.
      }
      try {
        connection.close();
      } catch (Exception ignored) {
        // Broker may already be unavailable.
      }
    }
  }
}
