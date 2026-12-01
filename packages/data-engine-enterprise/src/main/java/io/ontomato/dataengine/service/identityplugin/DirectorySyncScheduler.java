package io.ontomato.dataengine.service.identityplugin;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ScheduledFuture;

import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.support.CronTrigger;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * 按身份插件配置的 {@code directoryPolicy.cron} 注册定时目录同步任务（复用核心 {@link TaskScheduler}）。
 * cron 为 "-" 或空时不注册；单次运行失败只记日志，不阻塞其他插件调度。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class DirectorySyncScheduler {

    private final IdentityPluginRegistry registry;
    private final DirectorySyncEngine syncEngine;
    private final TaskScheduler taskScheduler;

    private final List<ScheduledFuture<?>> scheduledTasks = new ArrayList<>();

    @PostConstruct
    public void scheduleConfiguredPlugins() {
        for (IdentityPluginConfig plugin : registry.enabled()) {
            if (!plugin.allows(Capability.DIRECTORY)) {
                continue;
            }
            String cron = plugin.directoryPolicy().cron();
            if (cron == null || cron.isBlank() || "-".equals(cron.trim())) {
                continue;
            }
            CronTrigger trigger = new CronTrigger(cron.trim());
            ScheduledFuture<?> future = taskScheduler.schedule(() -> runScheduled(plugin.id()), trigger);
            if (future != null) {
                scheduledTasks.add(future);
                log.info("Scheduled directory sync for identity plugin [{}] with cron [{}]", plugin.id(), cron.trim());
            }
        }
    }

    private void runScheduled(String pluginId) {
        try {
            var report = syncEngine.sync(pluginId, "SCHEDULED", "scheduler");
            log.info("Scheduled directory sync for plugin [{}] finished with status={}", pluginId, report.status());
        } catch (RuntimeException e) {
            log.error("Scheduled directory sync for plugin [{}] failed: {}", pluginId, e.getMessage());
        }
    }

    @PreDestroy
    public void cancelAll() {
        for (ScheduledFuture<?> future : scheduledTasks) {
            future.cancel(false);
        }
        scheduledTasks.clear();
    }
}
