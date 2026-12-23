package com.aicoder.server.support;

import java.io.IOException;
import java.io.InputStream;
import java.io.PipedInputStream;
import java.io.PipedOutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;

import com.aicoder.server.task.Task;
import com.aicoder.server.worker.WorkerHandle;
import com.aicoder.server.worker.WorkerLauncher;
import com.aicoder.server.workspace.Workspace;

/**
 * 假 Worker（H19：先用它测重复提交与队列饱和）。没有进程，但管道上走的是同一套契约：
 * 每行一个事件，序号逐行加一，最后一条是终态。停止文件照样会被写，听不听由行为决定。
 */
public class FakeWorkerLauncher implements WorkerLauncher {

    public static final String TERMINAL = "run_finished";

    /** 一个假 Worker 启动之后做什么。 */
    @FunctionalInterface
    public interface Behaviour {
        void run(Session session) throws Exception;
    }

    /** 启动、一次模型调用、一次工具调用，然后成功。 */
    public static final Behaviour SUCCESS = session -> {
        session.emit("run_started");
        session.emit("model_call");
        session.emit("tool_call");
        session.emit("tool_result");
        session.finish("succeeded", "checks_passed");
    };

    /** 发了三条事件之后停住，等测试放行；放行后再发几条，然后成功。 */
    public static Behaviour gated(CountDownLatch gate) {
        return session -> {
            session.emit("run_started");
            session.emit("budget_updated");
            session.emit("model_call");
            session.await(gate);
            session.emit("tool_call");
            session.emit("tool_result");
            session.finish("succeeded", "checks_passed");
        };
    }

    /** 不理停止文件，也不结束：每 100 毫秒往工作区里追加一行，直到被结束。 */
    public static final Behaviour STUBBORN = session -> {
        session.emit("run_started");
        session.emit("tool_call");
        while (session.isAlive()) {
            session.append("heartbeat.txt", "still running\n");
            session.pause(Duration.ofMillis(100));
        }
    };

    /** 被请求停止之后反而报告成功：这就是“迟到的成功事件”。 */
    public static final Behaviour LATE_SUCCESS = session -> {
        session.emit("run_started");
        session.write("a.txt", "first\n");
        session.emit("tool_result");
        session.awaitStop();
        session.finish("succeeded", "checks_passed");
    };

    /** 发了两条事件就没了，没有终态，退出码 1。 */
    public static final Behaviour DIES = session -> {
        session.emit("run_started");
        session.emit("tool_call");
        session.end(1);
    };

    private final Map<String, Behaviour> behaviours = new ConcurrentHashMap<>();
    private final Map<String, Session> sessions = new ConcurrentHashMap<>();
    private final List<Session> started = new ArrayList<>();

    /** 某个工作区的 Worker 用哪种行为；没指定的用 {@link #SUCCESS}。 */
    public void behaviour(String workspace, Behaviour behaviour) {
        behaviours.put(workspace, behaviour);
    }

    /** 启动过多少个 Worker。 */
    public synchronized int starts() {
        return started.size();
    }

    public synchronized List<Session> started() {
        return List.copyOf(started);
    }

    public Session session(String taskId) {
        return sessions.get(taskId);
    }

    @Override
    public synchronized WorkerHandle launch(Workspace workspace, Task task, Path stopFile) throws IOException {
        Session session = new Session(task.getId(), workspace.name(), workspace.path(), stopFile);
        sessions.put(task.getId(), session);
        started.add(session);
        Behaviour behaviour = behaviours.getOrDefault(workspace.name(), SUCCESS);
        Thread thread = new Thread(() -> {
            try {
                behaviour.run(session);
                session.end(0);
            } catch (InterruptedException interrupted) {
                // it was killed
            } catch (Exception ended) {
                // the pipes were closed under it (killed, or nobody is reading), or the behaviour stopped
            }
        }, "fake-worker-" + task.getId());
        thread.setDaemon(true);
        session.thread = thread;
        thread.start();
        return session;
    }

    /** 一次假 Worker 的运行。测试通过它看 Worker 做了什么、让它停在某一步。 */
    public final class Session implements WorkerHandle {
        private final String taskId;
        private final String workspace;
        private final Path directory;
        private final Path stopFile;
        private final PipedInputStream outIn = new PipedInputStream(256 * 1024);
        private final PipedInputStream errIn = new PipedInputStream(256 * 1024);
        private final PipedOutputStream out = new PipedOutputStream(outIn);
        private final PipedOutputStream err = new PipedOutputStream(errIn);
        private final CountDownLatch exited = new CountDownLatch(1);
        private final CountDownLatch stopAsked = new CountDownLatch(1);
        private final String runId;
        private final AtomicInteger seq = new AtomicInteger();
        private final List<String> lines = new ArrayList<>();   // what went on the wire, in order
        private final Instant startedAt = Instant.now();
        volatile Thread thread;
        volatile boolean alive = true;
        volatile boolean killed;
        volatile boolean stopRequested;
        volatile int exitCode = -1;

        Session(String taskId, String workspace, Path directory, Path stopFile) throws IOException {
            this.taskId = taskId;
            this.workspace = workspace;
            this.directory = directory;
            this.stopFile = stopFile;
            this.runId = "run-fake-" + taskId.substring(0, 8);
        }

        public String workspace() {
            return workspace;
        }

        public Path directory() {
            return directory;
        }

        public Path stopFile() {
            return stopFile;
        }

        public Instant launchInstant() {
            return startedAt;
        }

        public String runId() {
            return runId;
        }

        public boolean isAlive() {
            return alive;
        }

        /** 写到管道上的行数。 */
        public synchronized int emitted() {
            return lines.size();
        }

        /** 写进工作区的文件（相对路径）。 */
        public synchronized void write(String relative, String content) throws IOException {
            Path file = directory.resolve(relative);
            Files.createDirectories(file.getParent());
            Files.writeString(file, content, StandardCharsets.UTF_8);
        }

        public synchronized void append(String relative, String content) throws IOException {
            Path file = directory.resolve(relative);
            Files.createDirectories(file.getParent());
            Files.writeString(file, content, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        }

        /** 一条事件，载荷为空。 */
        public void emit(String kind) throws IOException {
            emit(kind, "{}");
        }

        /** 一条事件；{@code payload} 是一段 JSON。 */
        public synchronized void emit(String kind, String payload) throws IOException {
            emitRaw(envelope(seq.incrementAndGet(), kind, payload));
        }

        /** 终态那一行。 */
        public void finish(String status, String finishReason) throws IOException {
            emit(TERMINAL, "{\"status\": \"" + status + "\", \"finish_reason\": \"" + finishReason
                    + "\", \"reason\": \"fake worker says " + status + "\"}");
        }

        /** 把一行原样放上管道——包括故意不合契约的行。 */
        public synchronized void emitRaw(String line) throws IOException {
            if (!alive) {
                throw new IOException("the worker is gone");
            }
            lines.add(line);
            out.write((line + "\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
        }

        /** 合乎契约的一行，序号由调用方给。 */
        public String envelope(long seq, String kind, String payload) {
            return "{\"schema_version\": 1, \"task_id\": \"task-" + taskId.substring(0, 8) + "\", \"run_id\": \"" + runId
                    + "\", \"seq\": " + seq + ", \"kind\": \"" + kind + "\", \"payload\": " + payload + "}";
        }

        /** 等测试放行。 */
        public void await(CountDownLatch gate) throws InterruptedException {
            gate.await();
        }

        /** 一直等到被请求停止。 */
        public void awaitStop() throws InterruptedException {
            stopAsked.await();
        }

        public void pause(Duration duration) throws InterruptedException {
            TimeUnit.MILLISECONDS.sleep(duration.toMillis());
        }

        /** 自己结束：没有终态，退出码是 {@code code}。 */
        public void end(int code) {
            if (alive) {
                alive = false;
                exitCode = code;
                closePipes();
                exited.countDown();
            }
        }

        private void closePipes() {
            try {
                out.close();
            } catch (IOException ignored) {
                // already closed
            }
            try {
                err.close();
            } catch (IOException ignored) {
                // already closed
            }
        }

        public int exitCode() {
            return exitCode;
        }

        /** 服务有没有先请求正常停止。 */
        public boolean stopRequested() {
            return stopRequested;
        }

        /** 服务有没有结束它。 */
        public boolean killed() {
            return killed;
        }

        // -- what the service sees ---------------------------------------------
        @Override
        public long pid() {
            return -1;
        }

        @Override
        public Optional<Instant> startedAt() {
            return Optional.empty();
        }

        @Override
        public InputStream stdout() {
            return outIn;
        }

        @Override
        public InputStream stderr() {
            return errIn;
        }

        @Override
        public int waitFor() throws InterruptedException {
            exited.await();
            return exitCode;
        }

        @Override
        public boolean awaitExit(Duration timeout) throws InterruptedException {
            return exited.await(timeout.toMillis(), TimeUnit.MILLISECONDS);
        }

        @Override
        public void requestStop() throws IOException {
            stopRequested = true;
            Files.createDirectories(stopFile.getParent());
            Files.writeString(stopFile, "stop\n", StandardCharsets.UTF_8);
            stopAsked.countDown();
        }

        @Override
        public void kill() {
            killed = true;
            thread.interrupt();
            end(137);
        }
    }

    /** 等一个条件成立；超时返回 false。 */
    public static boolean eventually(Duration timeout, Supplier<Boolean> condition) throws InterruptedException {
        long deadline = System.nanoTime() + timeout.toNanos();
        while (System.nanoTime() < deadline) {
            if (condition.get()) {
                return true;
            }
            TimeUnit.MILLISECONDS.sleep(25);
        }
        return condition.get();
    }
}
