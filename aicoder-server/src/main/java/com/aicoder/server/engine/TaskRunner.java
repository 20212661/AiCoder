package com.aicoder.server.engine;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

import com.aicoder.server.config.ServerProperties;
import com.aicoder.server.task.Task;
import com.aicoder.server.task.TaskEvent;
import com.aicoder.server.task.TaskRepository;
import com.aicoder.server.task.TaskRepository.Outcome;
import com.aicoder.server.task.TaskStatus;
import com.aicoder.server.worker.Processes;
import com.aicoder.server.worker.WorkerHandle;
import com.aicoder.server.worker.WorkerLauncher;
import com.aicoder.server.workspace.Workspace;
import com.aicoder.server.workspace.WorkspaceRegistry;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Component;

/**
 * 一个任务从启动进程到写下结局。Java 管进程和状态，Python 负责执行和验收：
 * 什么算成功只来自 Python 的有效终态（{@link EventStreamVerifier}），其余结局都是这里写的。
 *
 * <p>时间线：{@code queued → running}（带版本核对，排队时被取消的任务不会启动）→ 读
 * Worker 的标准输出，逐行核对后入库（{@code run_finished} 先暂存）→ 进程退出 → 排空管道
 * → 整条流和退出码一起核对 → 写下终态和那条终态事件（同一个事务）。
 */
@Component
public class TaskRunner {

    private static final Logger log = LoggerFactory.getLogger(TaskRunner.class);

    private final TaskRepository repository;
    private final WorkspaceRegistry registry;
    private final WorkerLauncher launcher;
    private final ServerProperties properties;
    private final Admission admission;
    private final TaskExecutors executors;
    private final EventNotifier notifier;
    private final ObjectMapper json;
    private final ConcurrentMap<String, Run> runs = new ConcurrentHashMap<>();
    private final Path stopFiles;

    public TaskRunner(TaskRepository repository, WorkspaceRegistry registry, WorkerLauncher launcher,
                      ServerProperties properties, Admission admission, TaskExecutors executors,
                      EventNotifier notifier, ObjectMapper json) {
        this.repository = repository;
        this.registry = registry;
        this.launcher = launcher;
        this.properties = properties;
        this.admission = admission;
        this.executors = executors;
        this.notifier = notifier;
        this.json = json;
        this.stopFiles = Path.of(properties.getDataDir()).toAbsolutePath().normalize().resolve("stop");
    }

    /** 任务已入库（排队中）：排进执行池。 */
    public void enqueue(Task task) {
        executors.submit(task.getId(), () -> run(task.getId()));
    }

    /** 排队中的任务被取消了：把它从队列里拿回来。 */
    public void discard(String taskId) {
        executors.discard(taskId);
        admission.release(taskId);
        notifier.wake(taskId);
    }

    /**
     * 请求停止一个运行中的任务：先写停止文件，等一段宽限时间让 Worker 在安全点自己结束；
     * 没停就结束整棵进程树。调用方阻塞到那一步做完，结局由本类的运行线程写下。
     */
    public void stop(String taskId) {
        Run run = runs.get(taskId);
        if (run != null) {
            run.stopWithin(Duration.ofSeconds(properties.getCancelGraceSeconds()));
        }
    }

    /** 服务要停了：不请求、不等待，直接结束进程。 */
    public void kill(String taskId) {
        Run run = runs.get(taskId);
        if (run != null) {
            run.killNow();
        }
    }

    void run(String taskId) {
        Run run = new Run(taskId);
        runs.put(taskId, run);
        try {
            run.call();
        } catch (Throwable error) {  // the task must not be left "running" with nobody watching
            log.error("task {}: the service lost track of its worker", taskId, error);
            Task task = repository.find(taskId).orElse(null);
            if (task != null && task.getStatus().isActive()) {
                repository.move(taskId, task.getStatus(), TaskStatus.INTERRUPTED, task.getVersion(),
                        "service_error", "任务服务内部出错，没有人再照看这个进程：" + error);
            }
            run.killNow();
        } finally {
            runs.remove(taskId, run);
            admission.release(taskId);
            executors.forget(taskId);
            notifier.wake(taskId);
        }
    }

    /** 一个任务的一次运行。 */
    final class Run {
        private final String id;
        private final EventStreamVerifier verifier = new EventStreamVerifier(json);
        private final Ring stderr = new Ring(60, 8192);
        private final AtomicBoolean stopRequested = new AtomicBoolean();
        private final AtomicBoolean stopApplied = new AtomicBoolean();
        private volatile WorkerHandle handle;
        private volatile boolean done;
        private volatile String howStopped = "";
        private EventStreamVerifier.Line pendingTerminal;  // the run_finished line, kept until the process exit

        Run(String id) {
            this.id = id;
        }

        void call() {
            Task task = repository.find(id).orElse(null);
            if (task == null) {
                return;
            }
            // 排队时被取消的任务状态已不是 QUEUED：这里匹配不到行，什么都不会启动。
            if (!repository.move(id, TaskStatus.QUEUED, TaskStatus.RUNNING, task.getVersion(), null, null)) {
                log.info("task {}: no longer queued — nothing starts", id);
                return;
            }
            notifier.wake(id);
            Path stopFile = stopFiles.resolve(id + ".stop");
            WorkerHandle worker;
            try {
                Workspace workspace = registry.get(task.getWorkspace());
                if (workspace == null) {
                    throw new IllegalStateException("workspace '" + task.getWorkspace() + "' is no longer registered");
                }
                Files.createDirectories(stopFiles);
                Files.deleteIfExists(stopFile);  // 上一次留下的停止请求不能停掉这一次
                worker = launcher.launch(workspace, task, stopFile);
            } catch (IOException | RuntimeException error) {
                log.warn("task {}: the worker could not be started", id, error);
                repository.finish(id, TaskStatus.RUNNING, new Outcome(TaskStatus.FAILED, "worker_launch_failed",
                        "进程没有启动：" + error, null, null, null), task.getVersion() + 1, null);
                return;
            }
            handle = worker;
            repository.setWorker(id, worker.pid() >= 0 ? worker.pid() : null, worker.startedAt().orElse(null));
            log.info("task {}: worker pid {} started in {}", id, worker.pid(), task.getWorkspace());
            Map<Long, Instant> family = new ConcurrentHashMap<>();   // 由它派生的进程，运行期间持续记下
            Thread tracker = track(worker, family);

            Thread stdout = pump("stdout", worker.stdout(), this::ingest);
            Thread errors = pump("stderr", worker.stderr(), stderr::add);
            if (stopRequested.get()) {  // the cancel arrived while the process was starting
                stopWithin(Duration.ofSeconds(properties.getCancelGraceSeconds()));
            }
            int exit;
            try {
                exit = worker.waitFor();
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
                exit = -1;
            }
            // Worker 已经结束；管道里可能还有它临终写下的内容，排空后再下结论。
            Duration drain = Duration.ofSeconds(properties.getDrainTimeoutSeconds());
            join(stdout, drain);
            join(errors, drain);
            done = true;
            // Worker 自己不在了，它派生的进程可能还在跑（Windows 上的解释器、没跑完的命令）：一并结束，
            // 否则状态说的是“中断”，工作区里却还有人在写。
            int survivors = Processes.killSurvivors(family);
            log.info("task {}: worker ended with exit {}; processes it had started: {}, still alive afterwards: {}",
                    id, exit, family.size(), survivors);
            conclude(exit, survivors);
            try {
                Files.deleteIfExists(stopFile);
            } catch (IOException error) {
                log.debug("task {}: the stop file could not be removed", id, error);
            }
        }

        /** 请求停止，最多等 {@code grace}，没停就结束进程树。只会做一次。 */
        void stopWithin(Duration grace) {
            stopRequested.set(true);
            WorkerHandle worker = handle;
            if (worker == null || !stopApplied.compareAndSet(false, true)) {
                return;  // 还没启动完（启动之后会再看一眼），或者已经停过了
            }
            try {
                worker.requestStop();
                howStopped = "已写停止文件";
                log.info("task {}: stop requested; waiting up to {} s for the worker to stop on its own", id,
                        grace.toSeconds());
                if (!worker.awaitExit(grace)) {
                    howStopped = "宽限时间 " + grace.toSeconds() + " 秒内没有停止，已结束它的进程树";
                    log.info("task {}: the worker did not stop in time — ending its process tree", id);
                    worker.kill();
                    worker.awaitExit(Duration.ofSeconds(properties.getKillTimeoutSeconds()));
                }
            } catch (IOException error) {
                log.warn("task {}: the stop file could not be written — ending the worker", id, error);
                howStopped = "停止文件写不进去，已结束它的进程树";
                worker.kill();
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
            }
        }

        /** 不请求、不等待：立刻结束进程树。 */
        void killNow() {
            stopRequested.set(true);
            if (stopApplied.compareAndSet(false, true)) {
                howStopped = "服务停止，已结束它的进程树";
                WorkerHandle worker = handle;
                if (worker != null) {
                    worker.kill();
                }
            }
        }

        /** 每 250 毫秒记一次 Worker 此刻的子孙进程，直到它结束。 */
        private Thread track(WorkerHandle worker, Map<Long, Instant> family) {
            Thread thread = new Thread(() -> {
                while (!done) {
                    for (WorkerHandle.ChildProcess child : worker.descendants()) {
                        if (child.startedAt() != null) {
                            family.putIfAbsent(child.pid(), child.startedAt());
                        }
                    }
                    try {
                        Thread.sleep(250);
                    } catch (InterruptedException stopped) {
                        return;
                    }
                }
            }, "worker-" + id + "-family");
            thread.setDaemon(true);
            thread.start();
            return thread;
        }

        private Thread pump(String name, InputStream in, Consumer<String> sink) {
            Thread thread = new Thread(() -> {
                try (BufferedReader reader = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8),
                        64 * 1024)) {
                    String line;
                    while (!done && (line = reader.readLine()) != null) {
                        sink.accept(line);
                    }
                } catch (IOException error) {
                    log.debug("task {}: the {} pipe closed", id, name, error);
                }
            }, "worker-" + id + "-" + name);
            thread.setDaemon(true);
            thread.start();
            return thread;
        }

        private static void join(Thread thread, Duration timeout) {
            try {
                thread.join(timeout.toMillis());
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
            }
        }

        /** Worker 的一行：核对后入库。终态那一行先暂存，等进程退出再决定采不采信。 */
        private void ingest(String line) {
            if (done) {
                return;
            }
            EventStreamVerifier.Line parsed = verifier.accept(line);
            if (parsed == null || parsed.kind() == EventStreamVerifier.Kind.IGNORED) {
                return;  // 空行，或者这条流已经不符合契约：之后的一律不存
            }
            switch (parsed.kind()) {
                case TERMINAL -> pendingTerminal = parsed;
                case EVENT -> {
                    boolean stored;
                    try {
                        stored = repository.appendEvent(new TaskEvent(parsed.runId(), parsed.seq(), id, parsed.name(),
                                line, Instant.now()));
                    } catch (DuplicateKeyException duplicate) {
                        stored = false;  // (run_id, seq) 已存在：唯一约束挡下的重复
                    }
                    if (!stored) {
                        repository.noteLate(id, parsed.describe() + " — the task was no longer running");
                    } else if (EventStreamVerifier.STARTED.equals(parsed.name())) {
                        repository.setRun(id, parsed.event().path("payload").path("task_id").asText(null),
                                parsed.runId());
                    }
                }
                case IGNORED -> throw new IllegalStateException("an ignored line is never ingested");
            }
            notifier.wake(id);
        }

        /** 进程已退出：整条流和退出码一起核对，写下结局。{@code survivors} 是随后一并结束的残留进程数。 */
        private void conclude(int exit, int survivors) {
            Task current = repository.find(id).orElse(null);
            if (current == null) {
                return;
            }
            EventStreamVerifier.Verdict verdict = verifier.verify(exit);
            String tail = stderr.text();
            Outcome outcome;
            TaskEvent terminal = null;
            switch (current.getStatus()) {
                case CANCELLING -> {
                    if (verdict.trusted() && "cancelled".equals(verdict.status())) {
                        outcome = new Outcome(TaskStatus.CANCELLED, verdict.finishReason(),
                                "已取消。" + howStopped + "。" + orEmpty(verdict.reasonText()), exit,
                                payloadOf(verdict), tail);
                        terminal = terminalEvent(verdict);
                    } else {
                        // 取消已被接受：之后到达的终态一概不采信，只留下计数
                        if (verdict.terminal() != null) {
                            repository.noteLate(id, pendingTerminal.describe() + " — arrived after the cancel; "
                                    + "not accepted");
                        }
                        outcome = new Outcome(TaskStatus.CANCELLED, "cancelled_by_user",
                                "已取消。" + howStopped + "。" + whyNotTrusted(verdict, exit, tail), exit, null, tail);
                    }
                }
                case RUNNING -> {
                    if (verdict.trusted()) {
                        outcome = new Outcome(TaskStatus.fromApiName(verdict.status()).orElseThrow(),
                                verdict.finishReason(), orEmpty(verdict.reasonText()), exit, payloadOf(verdict), tail);
                        terminal = terminalEvent(verdict);
                    } else if (exit == EventStreamVerifier.EXIT_CODES.get(EventStreamVerifier.USAGE_EXIT)
                            && verifier.lines() == 0) {
                        // 退出码 2 且没有任何事件：Worker 什么都没跑（用法或配置错误，例如没有密钥）
                        outcome = new Outcome(TaskStatus.FAILED, "usage_error",
                                "Worker 什么都没有运行（退出码 2）。" + lastLines(tail), exit, null, tail);
                    } else {
                        outcome = new Outcome(TaskStatus.INTERRUPTED, verdict.code(),
                                "没有可信终态：" + whyNotTrusted(verdict, exit, tail) + " 不会自动重新提交。", exit,
                                null, tail);
                    }
                }
                default -> {
                    return;  // 已经由别的方式结束（服务停止、启动时的恢复）：不覆盖
                }
            }
            if (survivors > 0) {
                outcome = new Outcome(outcome.status(), outcome.finishReason(), outcome.reason()
                        + " Worker 结束后还有 " + survivors + " 个由它启动的进程在运行，已一并结束。", outcome.exitCode(),
                        outcome.result(), outcome.stderrTail());
            }
            boolean written = repository.finish(id, current.getStatus(), outcome, current.getVersion(), terminal);
            if (written) {
                log.info("task {}: {} / {} (exit {}, {} events)", id, outcome.status().apiName(),
                        outcome.finishReason(), exit, current.getLastSeq());
            } else {
                log.info("task {}: ended elsewhere while the worker was concluding — nothing written", id);
            }
            notifier.wake(id);
        }

        private TaskEvent terminalEvent(EventStreamVerifier.Verdict verdict) {
            if (pendingTerminal == null) {
                return null;
            }
            return new TaskEvent(pendingTerminal.runId(), pendingTerminal.seq(), id, EventStreamVerifier.TERMINAL,
                    pendingTerminal.raw(), Instant.now());
        }

        private String payloadOf(EventStreamVerifier.Verdict verdict) {
            return verdict.terminal() == null ? null : verdict.terminal().toString();
        }

        private String whyNotTrusted(EventStreamVerifier.Verdict verdict, int exit, String tail) {
            String last = currentLastEvent();
            String basis = "进程以退出码 " + exit + " 结束，最后一条入库的事件是" + last + "。";
            if (EventStreamVerifier.NO_TERMINAL.equals(verdict.code())) {
                return basis + " 流里没有终态。";
            }
            return basis + " 流不符合契约：" + String.join("；", verdict.problems()) + "。";
        }

        private String currentLastEvent() {
            return repository.find(id).map(Task::getLastSeq).filter(seq -> seq > 0)
                    .map(seq -> "第 " + seq + " 条").orElse("（一条都没有）");
        }
    }

    /** 日志的末尾：最多 {@code lines} 行、{@code characters} 个字符。 */
    static final class Ring {
        private final int lines;
        private final int characters;
        private final Deque<String> kept = new ArrayDeque<>();
        private int size;

        Ring(int lines, int characters) {
            this.lines = lines;
            this.characters = characters;
        }

        synchronized void add(String line) {
            kept.addLast(line);
            size += line.length();
            while (kept.size() > lines || (size > characters && kept.size() > 1)) {
                size -= kept.removeFirst().length();
            }
        }

        synchronized String text() {
            return String.join("\n", kept);
        }
    }

    static String orEmpty(String text) {
        return text == null ? "" : text;
    }

    static String lastLines(String text) {
        List<String> lines = List.of(text.split("\n"));
        return lines.size() <= 3 ? text : String.join(" | ", lines.subList(lines.size() - 3, lines.size()));
    }
}
