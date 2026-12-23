package com.aicoder.server.engine;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentMap;
import java.util.concurrent.FutureTask;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import com.aicoder.server.config.ServerProperties;
import org.springframework.beans.factory.DisposableBean;
import org.springframework.stereotype.Component;

/**
 * 执行池：固定 {@code concurrency} 个线程，每个线程同一时刻照看一个 Python 进程。
 * 队列本身不设上限——上限由 {@link Admission} 的名额决定，两者一起构成有界的执行池。
 */
@Component
public class TaskExecutors implements DisposableBean {

    private final ThreadPoolExecutor workers;
    private final ConcurrentMap<String, FutureTask<Void>> submitted = new ConcurrentHashMap<>();

    public TaskExecutors(ServerProperties properties) {
        int threads = Math.max(1, properties.getConcurrency());
        AtomicInteger sequence = new AtomicInteger();
        ThreadFactory factory = runnable -> {
            Thread thread = new Thread(runnable, "task-worker-" + sequence.incrementAndGet());
            thread.setDaemon(true);
            return thread;
        };
        this.workers = new ThreadPoolExecutor(threads, threads, 0L, TimeUnit.MILLISECONDS, new LinkedBlockingQueue<>(),
                factory);
    }

    /** 排进执行池。{@code job} 抛出的异常由调用方自己记，{@link FutureTask} 会把它吞掉。 */
    public void submit(String taskId, Runnable job) {
        FutureTask<Void> task = new FutureTask<>(job, null);
        submitted.put(taskId, task);
        workers.execute(task);
    }

    /** 把一个还在排队的任务拿回来（它被取消了）；已经开始或已经不在队列里返回 false。 */
    public boolean discard(String taskId) {
        FutureTask<Void> task = submitted.remove(taskId);
        return task != null && workers.remove(task);
    }

    /** 已经开始的那个任务结束了：它的 FutureTask 不必再留着。 */
    public void forget(String taskId) {
        submitted.remove(taskId);
    }

    public int running() {
        return workers.getActiveCount();
    }

    public int waiting() {
        return workers.getQueue().size();
    }

    public Map<String, Integer> sizes() {
        return Map.of("running", running(), "queued", waiting());
    }

    @Override
    public void destroy() {
        shutdown();
    }

    /** 不再领走排队中的任务；正在运行的不受影响。 */
    public void shutdown() {
        workers.shutdownNow();
    }
}
