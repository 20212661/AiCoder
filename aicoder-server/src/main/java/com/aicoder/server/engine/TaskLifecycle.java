package com.aicoder.server.engine;

import java.util.List;

import com.aicoder.server.task.Task;
import com.aicoder.server.task.TaskRepository;
import com.aicoder.server.task.TaskRepository.Outcome;
import com.aicoder.server.task.TaskStatus;
import com.aicoder.server.worker.Processes;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/**
 * 服务启动与停止时，未结束的任务怎么办——两条路都不会重新提交任务：
 *
 * <ul>
 *   <li>正常停止：把未结束的任务标成 {@code interrupted / service_stopping}，结束它们的进程。</li>
 *   <li>崩溃或被杀：什么都没来得及写。下一次启动时，库里仍是排队/运行/取消中的任务一律标成
 *       {@code interrupted / service_restarted}；上次启动的 Worker 如果还活着（进程号和启动时刻
 *       都对得上），结束它——否则它会继续改工作区而没有人看着。</li>
 * </ul>
 */
@Component
public class TaskLifecycle {

    private static final Logger log = LoggerFactory.getLogger(TaskLifecycle.class);

    private final TaskRepository repository;
    private final TaskExecutors executors;
    private final TaskRunner runner;

    public TaskLifecycle(TaskRepository repository, TaskExecutors executors, TaskRunner runner) {
        this.repository = repository;
        this.executors = executors;
        this.runner = runner;
    }

    /** 在服务开始接受请求之前执行。 */
    @PostConstruct
    void recover() {
        List<Task> active = repository.findActive();
        if (active.isEmpty()) {
            return;
        }
        for (Task task : active) {
            boolean orphan = task.getWorkerPid() != null
                    && Processes.isSameProcess(task.getWorkerPid(), task.getWorkerStartedAt());
            if (orphan) {
                Processes.killTree(ProcessHandle.of(task.getWorkerPid()).orElseThrow());
            }
            boolean queued = task.getStatus() == TaskStatus.QUEUED;
            String reason = (queued ? "服务重启时任务还在排队，没有启动。"
                    : "服务重启时任务尚未结束，没有可信终态。")
                    + (orphan ? " 上一次启动的 Worker 进程还在运行，已结束它。" : "")
                    + " 不会自动重新提交。";
            repository.finish(task.getId(), task.getStatus(),
                    new Outcome(TaskStatus.INTERRUPTED, "service_restarted", reason, null, null, null),
                    task.getVersion(), null);
            log.warn("task {}: was {} when the service stopped — now interrupted (service_restarted{})", task.getId(),
                    task.getStatus().apiName(), orphan ? ", its worker was still alive and has been ended" : "");
        }
    }

    /** 服务正常停止。 */
    @PreDestroy
    void shutdown() {
        executors.shutdown();  // 排队中的任务不再被领走
        for (Task task : repository.findActive()) {
            boolean queued = task.getStatus() == TaskStatus.QUEUED;
            boolean written = repository.finish(task.getId(), task.getStatus(),
                    new Outcome(TaskStatus.INTERRUPTED, "service_stopping",
                            queued ? "服务停止时任务还在排队，没有启动。 不会自动重新提交。"
                                    : "服务停止时任务尚未结束，进程已被结束，没有可信终态。 不会自动重新提交。",
                            null, null, null),
                    task.getVersion(), null);
            if (written && !queued) {
                runner.kill(task.getId());
            }
        }
    }
}
