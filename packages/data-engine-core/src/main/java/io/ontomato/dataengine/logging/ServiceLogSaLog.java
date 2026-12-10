package io.ontomato.dataengine.logging;

import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.config.SaTokenConfig;
import cn.dev33.satoken.log.SaLog;
import cn.dev33.satoken.log.SaLogForConsole;
import cn.dev33.satoken.util.StrFormatter;
import org.apache.logging.log4j.Level;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/** Route Sa-Token logs through Log4j2 so they follow ServiceLogPolicy formatting and redaction instead of raw System.out. */
@Component
public final class ServiceLogSaLog implements SaLog {
  private final Logger logger;

  @Autowired
  public ServiceLogSaLog() {
    this(LogManager.getLogger("cn.dev33.satoken"));
  }

  ServiceLogSaLog(Logger logger) {
    this.logger = logger;
  }

  @Override public void trace(String str, Object... args) { emit(SaLogForConsole.trace, Level.TRACE, str, args); }
  @Override public void debug(String str, Object... args) { emit(SaLogForConsole.debug, Level.DEBUG, str, args); }
  @Override public void info(String str, Object... args) { emit(SaLogForConsole.info, Level.INFO, str, args); }
  @Override public void warn(String str, Object... args) { emit(SaLogForConsole.warn, Level.WARN, str, args); }
  @Override public void error(String str, Object... args) { emit(SaLogForConsole.error, Level.ERROR, str, args); }
  @Override public void fatal(String str, Object... args) { emit(SaLogForConsole.fatal, Level.FATAL, str, args); }

  private void emit(int saLevel, Level level, String str, Object... args) {
    SaTokenConfig config = SaManager.getConfig();
    if (config == null || !Boolean.TRUE.equals(config.getIsLog()) || saLevel < config.getLogLevelInt()) return;
    if (!logger.isEnabled(level)) return;
    logger.log(level, StrFormatter.format(str, args));
  }
}
