package com.aicoder.server.engine;

import java.time.Duration;
import java.util.Map;

import com.aicoder.server.api.ApiException;
import com.aicoder.server.config.ServerProperties;
import com.aicoder.server.task.Task;
import com.aicoder.server.task.TaskRepository;
import com.aicoder.server.task.TaskStatus;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

/**
 * 取消。排队中的任务直接结束，不会启动；运行中的任务先请求正常停止，超时清理进程树，
 * 然后由运行线程写下 {@code cancelled}。取消一旦被接受，这个任务的结局就定了：
 * 之后到达的任何终态都只计数，不改状态。
 */
@Service
public class CancelService {

    private static final Logger log = LoggerFactory.getLogger(CancelService.class);

    /** 取消之后任务的状态；{@code settled} 为 false 表示进程还没停完（响应 202）。 */
    public record Result(Task task, boolean settled) {
    }

    private final TaskRepository repository;
    private final TaskRunner runner;
    private final EventNotifier notifier;
    private final ServerProperties properties;

    public CancelService(TaskRepository repository, TaskRunner runner, EventNotifier notifier,
                         ServerProperties properties) {
        this.repository = repository;
        this.runner = runner;
        this.notifier = notifier;
        this.properties = properties;
    }

    public Result cancel(String taskId) {
        for (int attempt = 0; attempt < 50; attempt++) {
            Task task = repository.find(taskId).orElseThrow(() -> ApiException.unknownTask(taskId));
            switch (task.getStatus()) {
                case QUEUED -> {
                    if (repository.move(taskId, TaskStatus.QUEUED, TaskStatus.CANCELLED, task.getVersion(),
                            "cancelled_before_start", "排队时被取消，没有启动进程。")) {
                        runner.discard(taskId);
                        log.info("task {}: cancelled while queued — nothing was started", taskId);
                        return new Result(get(taskId), true);
                    }
                    // 它刚刚被运行线程领走：再看一次，按运行中的任务处理
                }
                case RUNNING -> {
                    if (repository.move(taskId, TaskStatus.RUNNING, TaskStatus.CANCELLING, task.getVersion(), null,
                            "已请求取消，正在停止进程。")) {
                        log.info("task {}: cancel accepted while running", taskId);
                        notifier.wake(taskId);
                        runner.stop(taskId);
                        return awaitEnd(taskId);
                    }
                }
                case CANCELLING -> {
                    return awaitEnd(taskId);  // 另一个请求已经在停它：等同一个结局
                }
                default -> throw new ApiException(HttpStatus.CONFLICT, "already_finished",
                        "任务已经结束（" + task.getStatus().apiName() + "），取消不了。", Map.of("status",
                        task.getStatus().apiName()));
            }
        }
        throw new IllegalStateException("cancel of task " + taskId + " did not settle");
    }

    private Task get(String taskId) {
        return repository.find(taskId).orElseThrow(() -> ApiException.unknownTask(taskId));
    }

    /** 等运行线程写下结局：宽限时间 + 清理进程的时间 + 排空的时间，再加余量。 */
    private Result awaitEnd(String taskId) {
        long budget = properties.getCancelGraceSeconds() + properties.getKillTimeoutSeconds()
                + properties.getDrainTimeoutSeconds() + 30;
        long deadline = System.nanoTime() + Duration.ofSeconds(budget).toNanos();
        while (System.nanoTime() < deadline) {
            Task task = get(taskId);
            if (task.getStatus().isTerminal()) {
                return new Result(task, true);
            }
            try {
                Thread.sleep(50);
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
                break;
            }
        }
        return new Result(get(taskId), false);
    }
}
