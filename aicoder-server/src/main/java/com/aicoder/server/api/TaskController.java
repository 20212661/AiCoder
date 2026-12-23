package com.aicoder.server.api;

import java.net.URI;

import com.aicoder.server.engine.CancelService;
import com.aicoder.server.engine.EventStreamer;
import com.aicoder.server.engine.TaskService;
import com.aicoder.server.task.Task;
import com.aicoder.server.task.TaskRepository;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

/**
 * 四个接口。
 *
 * <pre>
 * POST /tasks                 提交。201 新建；200 同键同内容的重放；409 同键不同内容或工作区被占用；429 队列已满
 * GET  /tasks/{id}            查询：状态、原因、最后一条事件、进程的退出码
 * GET  /tasks/{id}/events     SSE 订阅，凭序号续传（Last-Event-ID 或 ?after=N）
 * POST /tasks/{id}/cancel     取消。200 已取消；202 还在停；409 已经结束
 * </pre>
 */
@RestController
@RequestMapping("/tasks")
public class TaskController {

    private final TaskService service;
    private final CancelService cancelService;
    private final EventStreamer streamer;
    private final TaskRepository repository;
    private final ObjectMapper json;

    public TaskController(TaskService service, CancelService cancelService, EventStreamer streamer,
                          TaskRepository repository, ObjectMapper json) {
        this.service = service;
        this.cancelService = cancelService;
        this.streamer = streamer;
        this.repository = repository;
        this.json = json;
    }

    @PostMapping
    public ResponseEntity<TaskView> create(@Valid @RequestBody CreateTaskRequest request,
                                           @RequestHeader(name = "Idempotency-Key", required = false) String headerKey) {
        TaskService.Created created = service.create(request.workspace(), request.goal(), request.idempotencyKey(),
                headerKey);
        TaskView view = view(created.task());
        if (created.replayed()) {
            return ResponseEntity.ok().header("Idempotent-Replay", "true").body(view);
        }
        return ResponseEntity.created(URI.create("/tasks/" + view.id())).body(view);
    }

    @GetMapping("/{id}")
    public TaskView get(@PathVariable String id) {
        return view(service.get(id));
    }

    @GetMapping("/{id}/events")
    public SseEmitter events(@PathVariable String id,
                             @RequestHeader(name = "Last-Event-ID", required = false) String lastEventId,
                             @RequestParam(name = "after", required = false) Long after) {
        long from = 0;
        if (lastEventId != null && !lastEventId.isBlank()) {
            from = Math.max(from, parseSeq(lastEventId, "Last-Event-ID"));
        }
        if (after != null) {
            if (after < 0) {
                throw new ApiException(HttpStatus.BAD_REQUEST, "invalid_after", "after 不能是负数。");
            }
            from = Math.max(from, after);
        }
        return streamer.open(id, from);
    }

    @PostMapping("/{id}/cancel")
    public ResponseEntity<TaskView> cancel(@PathVariable String id) {
        CancelService.Result result = cancelService.cancel(id);
        return ResponseEntity.status(result.settled() ? HttpStatus.OK : HttpStatus.ACCEPTED).body(view(result.task()));
    }

    private long parseSeq(String value, String name) {
        try {
            long seq = Long.parseLong(value.strip());
            if (seq < 0) {
                throw new NumberFormatException("negative");
            }
            return seq;
        } catch (NumberFormatException error) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "invalid_" + name.toLowerCase().replace('-', '_'),
                    name + " 必须是一个事件序号，收到的是 '" + value + "'。");
        }
    }

    private TaskView view(Task task) {
        return TaskView.of(task, repository.countEvents(task.getId()), json);
    }
}
