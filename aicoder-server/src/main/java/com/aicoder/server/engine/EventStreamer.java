package com.aicoder.server.engine;

import java.io.IOException;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import com.aicoder.server.api.ApiException;
import com.aicoder.server.config.ServerProperties;
import com.aicoder.server.task.Task;
import com.aicoder.server.task.TaskEvent;
import com.aicoder.server.task.TaskRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

/**
 * SSE 订阅：事件永远从库里按序号读出来发，从不从内存里转发——所以重连不会有缺口，也不会重复。
 *
 * <p>续传凭的是序号：请求头 {@code Last-Event-ID}（浏览器自动带）或查询参数 {@code after}，
 * 从它之后的那一条开始发。每条 SSE 的 {@code id} 就是事件的 {@code seq}，{@code event} 是事件种类，
 * {@code data} 是 Worker 写的那一行。任务到达终态并且事件都发完了，连接由服务端结束。
 */
@Component
public class EventStreamer {

    private static final Logger log = LoggerFactory.getLogger(EventStreamer.class);
    private static final Duration HEARTBEAT = Duration.ofSeconds(15);

    private final TaskRepository repository;
    private final EventNotifier notifier;
    private final ServerProperties properties;
    private final ConcurrentMap<String, AtomicInteger> subscribers = new ConcurrentHashMap<>();
    private final ExecutorService loops = Executors.newCachedThreadPool(runnable -> {
        Thread thread = new Thread(runnable, "sse-stream");
        thread.setDaemon(true);
        return thread;
    });

    public EventStreamer(TaskRepository repository, EventNotifier notifier, ServerProperties properties) {
        this.repository = repository;
        this.notifier = notifier;
        this.properties = properties;
    }

    /** 打开一条订阅；{@code after} 是客户端已经收到的最后一个序号（没有就是 0）。 */
    public SseEmitter open(String taskId, long after) {
        repository.find(taskId).orElseThrow(() -> ApiException.unknownTask(taskId));
        int count = subscribers.computeIfAbsent(taskId, key -> new AtomicInteger()).incrementAndGet();
        if (count > Math.max(1, properties.getMaxSubscribersPerTask())) {
            subscribers.get(taskId).decrementAndGet();
            throw new ApiException(HttpStatus.TOO_MANY_REQUESTS, "too_many_subscribers",
                    "这个任务的订阅已达上限。", null);
        }
        Subscription subscription = new Subscription(taskId, after);
        SseEmitter emitter = new SseEmitter(0L);  // 不设超时：连接由客户端或任务的终态结束
        emitter.onCompletion(subscription::close);
        emitter.onTimeout(subscription::close);
        emitter.onError(error -> subscription.close());
        subscription.unsubscribe = notifier.subscribe(taskId, id -> subscription.wakeups.offer(Boolean.TRUE));
        try {
            // 先把响应头发出去：没有新事件可发的时候，客户端不必等到第一次心跳
            emitter.send(SseEmitter.event().comment("open: events after " + after));
        } catch (IOException error) {
            subscription.close();
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "subscriber_gone",
                    "订阅刚建立就断开了。", null);
        }
        loops.execute(() -> pump(subscription, emitter));
        return emitter;
    }

    private void pump(Subscription subscription, SseEmitter emitter) {
        String taskId = subscription.taskId;
        try {
            while (subscription.open.get()) {
                Task task = repository.find(taskId).orElse(null);
                if (task == null) {
                    emitter.complete();
                    return;
                }
                List<TaskEvent> events = repository.eventsAfter(taskId, subscription.last);
                for (TaskEvent event : events) {
                    emitter.send(SseEmitter.event().id(Long.toString(event.seq())).name(event.kind())
                            .data(event.line(), MediaType.APPLICATION_JSON));
                    subscription.last = event.seq();
                }
                // 先读状态再查事件：终态与最后一条事件在同一个事务里写入，状态已是终态而事件查不到，就是真的发完了
                if (events.isEmpty() && task.getStatus().isTerminal()) {
                    emitter.complete();
                    return;
                }
                if (events.isEmpty()) {
                    boolean woken;
                    try {
                        woken = subscription.wakeups.poll(HEARTBEAT.toMillis(), TimeUnit.MILLISECONDS) != null;
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                        return;
                    }
                    if (!woken) {
                        emitter.send(SseEmitter.event().comment("keep-alive"));
                    }
                }
            }
        } catch (IOException | IllegalStateException closed) {
            log.debug("task {}: a subscriber went away", taskId, closed);
        } finally {
            subscription.close();
        }
    }

    /** 订阅者计数随连接的结束归还，只归还一次。 */
    private final class Subscription {
        private final String taskId;
        private final BlockingQueue<Object> wakeups = new ArrayBlockingQueue<>(1);
        private final AtomicBoolean open = new AtomicBoolean(true);
        private volatile long last;
        private volatile Runnable unsubscribe = () -> { };

        Subscription(String taskId, long after) {
            this.taskId = taskId;
            this.last = after;
        }

        void close() {
            if (open.compareAndSet(true, false)) {
                unsubscribe.run();
                AtomicInteger counter = subscribers.get(taskId);
                if (counter != null) {
                    counter.decrementAndGet();
                }
            }
        }
    }
}
