package com.aicoder.server.engine;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.HexFormat;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import com.aicoder.server.api.ApiException;
import com.aicoder.server.task.Task;
import com.aicoder.server.task.TaskRepository;
import com.aicoder.server.task.TaskStatus;
import com.aicoder.server.workspace.Workspace;
import com.aicoder.server.workspace.WorkspaceRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

/** 提交与查询。提交的规则：幂等键只建一个任务，队列满了明确拒绝，未登记的工作区不建任务。 */
@Service
public class TaskService {

    private static final Logger log = LoggerFactory.getLogger(TaskService.class);

    /** 新建的任务，或一次幂等重放（{@code replayed} 为 true）。 */
    public record Created(Task task, boolean replayed) {
    }

    private final TaskRepository repository;
    private final WorkspaceRegistry registry;
    private final Admission admission;
    private final TaskExecutors executors;
    private final TaskRunner runner;
    private final Object[] keyLocks = new Object[64];

    public TaskService(TaskRepository repository, WorkspaceRegistry registry, Admission admission,
                       TaskExecutors executors, TaskRunner runner) {
        this.repository = repository;
        this.registry = registry;
        this.admission = admission;
        this.executors = executors;
        this.runner = runner;
        for (int i = 0; i < keyLocks.length; i++) {
            keyLocks[i] = new Object();
        }
    }

    /**
     * 建一个任务。同一个幂等键、同样的内容返回原来的那个任务；同键不同内容是冲突。
     * 十个同样的请求同时到达时，一个一个处理：第一个建任务，其余九个都是重放。
     */
    public Created create(String workspaceName, String goal, String keyFromBody, String keyFromHeader) {
        String key = keyFromBody != null && !keyFromBody.isBlank() ? keyFromBody.strip() : keyFromHeader;
        if (key == null || key.isBlank()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "missing_idempotency_key",
                    "幂等键不能为空：请求体里的 idempotencyKey，或请求头 Idempotency-Key。");
        }
        Workspace workspace = workspaceName == null ? null : registry.get(workspaceName.strip());
        if (workspace == null) {
            // 名称里带路径分隔符、.. 或盘符的也走这里：请求不接收路径。
            throw new ApiException(HttpStatus.BAD_REQUEST, "unknown_workspace",
                    "未登记的工作区 '" + workspaceName + "'。可用的工作区：" + registry.all().stream().map(Workspace::name).toList());
        }
        String text = goal == null ? "" : goal.strip();
        if (text.startsWith("-")) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "invalid_goal", "需求文本不能以 - 开头。");
        }
        String hash = requestHash(workspace.name(), text);
        // 同一个键的请求一个一个来：先到的建任务，其余的看到它之后按重放返回。
        // 没有这一步，同时到达的九个请求会在“还没有这个键”的时候各自去抢队列名额。
        synchronized (lockFor(key)) {
            Optional<Task> existing = repository.findByIdempotencyKey(key);
            if (existing.isPresent()) {
                return replay(existing.get(), hash);
            }
            Task task = new Task();
            task.setId(UUID.randomUUID().toString().replace("-", ""));
            task.setIdempotencyKey(key);
            task.setRequestHash(hash);
            task.setWorkspace(workspace.name());
            task.setGoal(text);
            task.setStatus(TaskStatus.QUEUED);
            task.setVersion(1);
            task.setCreatedAt(Instant.now());
            if (!admission.admit(task.getId())) {
                throw new ApiException(HttpStatus.TOO_MANY_REQUESTS, "queue_full", "队列已满，任务没有被接受；稍后再试。",
                        Map.of("capacity", admission.capacity(), "available", admission.available(),
                                "running", executors.running(), "queued", executors.waiting()));
            }
            try {
                repository.insert(task);
            } catch (DuplicateKeyException duplicate) {
                // 工作区已有未结束的任务（同一个键的并发由上面的锁和这条唯一约束一起挡住）
                admission.release(task.getId());
                return repository.findByIdempotencyKey(key).map(found -> replay(found, hash))
                        .orElseThrow(() -> new ApiException(HttpStatus.CONFLICT, "workspace_busy",
                                "工作区 '" + workspace.name() + "' 已有一个未结束的任务；同一时间只能有一个。"));
            }
            log.info("task {} created for workspace '{}' (key '{}')", task.getId(), workspace.name(), key);
            runner.enqueue(task);
            return new Created(task, false);
        }
    }

    /** 幂等键的条带锁：单机单实例足够，数据库的唯一约束才是最终的保证。 */
    private Object lockFor(String key) {
        return keyLocks[Math.floorMod(key.hashCode(), keyLocks.length)];
    }

    private Created replay(Task existing, String hash) {
        if (!hash.equals(existing.getRequestHash())) {
            throw new ApiException(HttpStatus.CONFLICT, "idempotency_key_conflict",
                    "幂等键 '" + existing.getIdempotencyKey() + "' 已用于另一个请求（内容不同）。",
                    Map.of("taskId", existing.getId(), "status", existing.getStatus().apiName()));
        }
        return new Created(existing, true);
    }

    public Task get(String taskId) {
        return repository.find(taskId).orElseThrow(() -> ApiException.unknownTask(taskId));
    }

    /** 请求内容的摘要：工作区和需求文本。 */
    static String requestHash(String workspace, String goal) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest((workspace + "\n" + goal).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 is not available", error);
        }
    }
}
