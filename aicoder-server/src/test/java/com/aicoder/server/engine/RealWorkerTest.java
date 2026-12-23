package com.aicoder.server.engine;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.stream.Stream;

import com.aicoder.server.support.ServiceTest;
import com.aicoder.server.support.ServiceTest.Env;
import com.aicoder.server.task.TaskEvent;
import com.aicoder.server.task.TaskRepository.Outcome;
import com.aicoder.server.task.TaskStatus;
import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 集成：真实的 Python CLI。每个任务是一个真实的 {@code python -m aicoder exec --json} 子进程，
 * 只替换模型（脚本）；工作区是 {@code samples/} 的隔离副本，每个用例从初始状态开始。
 */
class RealWorkerTest extends ServiceTest {

    static final Path SAMPLES = Path.of("samples").toAbsolutePath();
    static final Env ENV = env(RealWorkerTest.class, 1, 2);   // one real worker at a time
    static final Map<String, Path> COPIES = new HashMap<>();
    static final String GOAL_A = "divider.py 的 divide(a, b) 没有参数校验：b 为 0 时抛出 ValueError('b must not be zero')。";
    static final String BROKEN_A = "def divide(a, b):\n    return a / b\n";
    static final String FIXED_A = "def divide(a, b):\n    if b == 0:\n        raise ValueError('b must not be zero')\n"
            + "    return a / b\n";

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) throws Exception {
        COPIES.put("divider-a", ENV.addSample("divider-a", SAMPLES.resolve("divider-a"),
                SAMPLES.resolve("scripts/divider-a.fix.json"), null));
        COPIES.put("divider-slow", ENV.addSample("divider-slow", SAMPLES.resolve("divider-a"),
                SAMPLES.resolve("scripts/divider-a.slow.json"), null));
        COPIES.put("divider-crash", ENV.addSample("divider-crash", SAMPLES.resolve("divider-a"),
                SAMPLES.resolve("scripts/divider-a.fix.json"), Map.of("AICODER_FAULT", "w5_after_write")));
        COPIES.put("divider-model", ENV.addSample("divider-model", SAMPLES.resolve("divider-a"), null, null));
        ENV.graceSeconds = 8;   // the pause in the slow sample is 4 seconds long
        ENV.register(registry);
    }

    @Test
    void successIsThePythonTerminalStateAndNothingElse() throws Exception {
        reset("divider-a");
        String id = create("divider-a", GOAL_A, "real-1").getBody().path("id").asText();
        JsonNode task = awaitTerminal(id, EVENTUALLY);

        assertThat(task.path("status").asText()).isEqualTo("succeeded");
        assertThat(task.path("finishReason").asText()).isEqualTo("checks_passed");
        assertThat(task.path("exitCode").asInt()).isZero();
        assertThat(task.path("result").path("status").asText()).isEqualTo("succeeded");
        Path divider = COPIES.get("divider-a").resolve("divider.py");
        assertThat(text(divider)).isEqualTo(FIXED_A);
        assertThat(task.path("result").path("changed_files").path("divider.py").asText()).isEqualTo(sha256(divider));
        assertThat(task.path("pythonTaskId").asText()).startsWith("task-");
        assertThat(task.path("runId").asText()).startsWith("run-");
        assertThat(task.path("workerPid").asLong()).isPositive();
        assertThat(task.path("stderrTail").asText()).contains("scripted run: no provider module was loaded");

        // the whole stream is in the database, in order, and ends with the one terminal state
        List<JsonNode> events = dbEvents(id);
        assertThat(seqs(events)).containsExactlyElementsOf(
                java.util.stream.LongStream.rangeClosed(1, events.size()).boxed().toList());
        assertThat(events.get(events.size() - 1).path("kind").asText()).isEqualTo("run_finished");
        assertThat(events.stream().filter(event -> "run_finished".equals(event.path("kind").asText())).count())
                .isEqualTo(1);
        assertThat(events.stream().map(event -> event.path("run_id").asText()).distinct().count()).isEqualTo(1);
        assertThat(task.path("eventCount").asLong()).isEqualTo(events.size());
        assertThat(task.path("lastEventKind").asText()).isEqualTo("run_finished");
        assertThat(task.path("lateEventsDropped").asLong()).isZero();
    }

    @Test
    void aCancelAsksTheWorkerToStopAndItStopsAtItsNextSafePoint() throws Exception {
        reset("divider-slow");
        Path copy = COPIES.get("divider-slow");
        String id = create("divider-slow", GOAL_A, "real-cancel").getBody().path("id").asText();
        // the first write is on disk: the run is inside its pause right now
        JsonNode running = await(id, SOON, task -> Files.exists(copy.resolve("a.txt"))
                && task.path("workerPid").asLong() > 0);
        long pid = running.path("workerPid").asLong();

        ResponseEntity<JsonNode> response = cancel(id);
        assertThat(response.getStatusCode().value()).isEqualTo(200);
        JsonNode task = response.getBody();
        assertThat(task.path("status").asText()).isEqualTo("cancelled");
        // the outcome is the worker's own terminal state, not something the service decided
        assertThat(task.path("finishReason").asText()).isEqualTo("user_cancelled");
        assertThat(task.path("exitCode").asInt()).isEqualTo(6);
        assertThat(task.path("result").path("status").asText()).isEqualTo("cancelled");
        assertThat(task.path("reason").asText()).contains("已写停止文件").doesNotContain("结束它的进程树");
        assertThat(task.path("lateEventsDropped").asLong()).isZero();
        List<JsonNode> events = dbEvents(id);
        assertThat(events.get(events.size() - 1).path("kind").asText()).isEqualTo("run_finished");
        assertThat(events.get(events.size() - 1).path("payload").path("status").asText()).isEqualTo("cancelled");

        // the second write was the next safe point: it never happened, while the run was stopping or after
        assertThat(text(copy.resolve("a.txt"))).isEqualTo("first\n");
        assertThat(Files.exists(copy.resolve("b.txt"))).isFalse();
        assertThat(Files.exists(ENV.data.resolve("stop").resolve(id + ".stop"))).isFalse();
        sleep(Duration.ofSeconds(6));   // longer than the pause that was left
        assertThat(Files.exists(copy.resolve("b.txt"))).isFalse();
        assertThat(ProcessHandle.of(pid)).isEmpty();
        JsonNode later = task(id);
        assertThat(later.path("version").asLong()).isEqualTo(task.path("version").asLong());
        assertThat(later.path("eventCount").asLong()).isEqualTo(events.size());
    }

    @Test
    void aWorkerKilledFromOutsideLeavesNoTerminalStateAndIsInterrupted() throws Exception {
        reset("divider-slow");
        Path copy = COPIES.get("divider-slow");
        long tasksOnThisSample = count("SELECT COUNT(*) FROM tasks WHERE workspace = 'divider-slow'");
        String id = create("divider-slow", GOAL_A, "real-kill").getBody().path("id").asText();
        // op_started with the first write on disk: the pause is beginning, the waiting command is on its way
        JsonNode running = await(id, SOON, task -> Files.exists(copy.resolve("a.txt"))
                && "op_started".equals(task.path("lastEventKind").asText()) && task.path("lastSeq").asLong() >= 15);
        long pid = running.path("workerPid").asLong();
        long lastSeq = running.path("lastSeq").asLong();
        assertThat(ProcessHandle.of(pid)).isPresent();
        // somebody else ends the worker — only the process the service started, not what it started itself
        assertThat(ProcessHandle.of(pid).orElseThrow().destroyForcibly()).isTrue();

        JsonNode task = awaitTerminal(id, EVENTUALLY);
        assertThat(task.path("status").asText()).isEqualTo("interrupted");
        assertThat(task.path("finishReason").asText()).isEqualTo("no_terminal_state");
        assertThat(task.path("exitCode").asInt()).isPositive();
        assertThat(task.path("lastSeq").asLong()).as("what was written before the end is all there").isEqualTo(lastSeq);
        assertThat(task.path("lastEventKind").asText()).isEqualTo("op_started");
        // "interrupted" means nothing of the task is running: the process the service started is gone, and the
        // work it had not done is never done. What it had started itself is tested in ProcessesTest — on this
        // machine the venv launcher's interpreter dies with the launcher, so here there is usually nothing left
        assertThat(task.path("reason").asText()).contains("没有可信终态").contains("不会自动重新提交");
        assertThat(ProcessHandle.of(pid)).isEmpty();
        assertThat(task.path("result").isNull()).isTrue();
        assertThat(count("SELECT COUNT(*) FROM task_events WHERE task_id = ? AND kind = 'run_finished'", id)).isZero();

        // nothing re-submits it, and the work it had not done stays undone
        sleep(Duration.ofSeconds(6));
        JsonNode later = task(id);
        assertThat(later.path("status").asText()).isEqualTo("interrupted");
        assertThat(later.path("version").asLong()).isEqualTo(task.path("version").asLong());
        assertThat(later.path("eventCount").asLong()).isEqualTo(task.path("eventCount").asLong());
        assertThat(Files.exists(copy.resolve("b.txt"))).isFalse();
        assertThat(count("SELECT COUNT(*) FROM tasks WHERE workspace = 'divider-slow'")).isEqualTo(tasksOnThisSample + 1);
    }

    @Test
    void aWorkerThatCrashesIsInterrupted() throws Exception {
        reset("divider-crash");
        String id = create("divider-crash", GOAL_A, "real-crash").getBody().path("id").asText();
        JsonNode task = awaitTerminal(id, EVENTUALLY);
        assertThat(task.path("status").asText()).isEqualTo("interrupted");
        assertThat(task.path("finishReason").asText()).isEqualTo("no_terminal_state");
        assertThat(task.path("exitCode").asInt()).isEqualTo(137);
        // the bytes are on disk — nobody recorded it
        assertThat(text(COPIES.get("divider-crash").resolve("divider.py"))).isEqualTo(FIXED_A);
        assertThat(task.path("result").isNull()).isTrue();
        assertThat(task.path("reason").asText()).contains("137").contains("不会自动重新提交");
        List<JsonNode> events = dbEvents(id);
        assertThat(events.get(events.size() - 1).path("kind").asText()).isNotEqualTo("run_finished");
        assertThat(events.stream().map(event -> event.path("run_id").asText()).distinct().count()).isEqualTo(1);

        sleep(Duration.ofSeconds(2));
        assertThat(task(id).path("version").asLong()).isEqualTo(task.path("version").asLong());
        assertThat(task(id).path("status").asText()).isEqualTo("interrupted");
    }

    @Test
    void tenIdenticalRequestsStartOnePythonWorker() throws Exception {
        reset("divider-a");
        ExecutorService pool = Executors.newFixedThreadPool(10);
        CountDownLatch go = new CountDownLatch(1);
        List<Future<ResponseEntity<JsonNode>>> sent = new ArrayList<>();
        for (int i = 0; i < 10; i++) {
            sent.add(pool.submit(() -> {
                go.await();
                return create("divider-a", GOAL_A, "real-same-key");
            }));
        }
        go.countDown();
        Set<String> ids = new HashSet<>();
        int created = 0;
        for (Future<ResponseEntity<JsonNode>> future : sent) {
            ResponseEntity<JsonNode> answer = future.get(30, TimeUnit.SECONDS);
            ids.add(answer.getBody().path("id").asText());
            created += answer.getStatusCode().value() == 201 ? 1 : 0;
        }
        pool.shutdownNow();
        assertThat(ids).hasSize(1);
        assertThat(created).isEqualTo(1);
        String id = ids.iterator().next();
        awaitTerminal(id, EVENTUALLY);
        assertThat(count("SELECT COUNT(*) FROM task_events WHERE task_id = ? AND kind = 'run_started'", id))
                .as("one process, one run").isEqualTo(1);
        assertThat(count("SELECT COUNT(DISTINCT run_id) FROM task_events WHERE task_id = ?", id)).isEqualTo(1);
        assertThat(text(COPIES.get("divider-a").resolve("divider.py"))).isEqualTo(FIXED_A);
    }

    @Test
    void aRealSuccessLineFromAnotherRunCannotEndACancelledTask() throws Exception {
        reset("divider-a");
        String ok = create("divider-a", GOAL_A, "real-late-ok").getBody().path("id").asText();
        awaitTerminal(ok, EVENTUALLY);
        String successLine = jdbc.queryForObject("SELECT line FROM task_events WHERE task_id = ? AND kind = 'run_finished'",
                String.class, ok);

        reset("divider-slow");
        String cancelled = create("divider-slow", GOAL_A, "real-late-cancel").getBody().path("id").asText();
        await(cancelled, SOON, task -> Files.exists(COPIES.get("divider-slow").resolve("a.txt")));
        JsonNode after = cancel(cancelled).getBody();
        assertThat(after.path("status").asText()).isEqualTo("cancelled");
        String runId = after.path("runId").asText();
        TaskEvent late = new TaskEvent(runId, after.path("lastSeq").asLong() + 1, cancelled, "run_finished",
                successLine, java.time.Instant.now());

        assertThat(repository.appendEvent(late)).isFalse();
        assertThat(repository.finish(cancelled, TaskStatus.CANCELLING,
                new Outcome(TaskStatus.SUCCEEDED, "checks_passed", "late", 0, "{}", null),
                after.path("version").asLong() - 1, late)).isFalse();
        assertThat(task(cancelled).path("status").asText()).isEqualTo("cancelled");
        assertThat(task(cancelled).path("result").path("status").asText()).isEqualTo("cancelled");
    }

    @Test
    void aWorkerWithoutAScriptNeedsAKeyAndSaysSo() throws Exception {
        // The workers of the tests never read this machine's AiCoder configuration (ServiceTest points
        // them at a file that does not exist), so a key in ~/.aicoder/settings.json does not reach them.
        // A key in the environment would: the worker inherits it — then this case cannot be made here.
        Assumptions.assumeTrue(System.getenv().keySet().stream().noneMatch(name -> name.endsWith("_API_KEY")),
                "this machine has a model key in its environment: without a script the worker would call a real model");
        reset("divider-model");
        String id = create("divider-model", GOAL_A, "real-nokey").getBody().path("id").asText();
        JsonNode task = awaitTerminal(id, EVENTUALLY);
        // exit code 2 and no events at all: nothing ran — a failure with the reason, not an interruption
        assertThat(task.path("status").asText()).isEqualTo("failed");
        assertThat(task.path("finishReason").asText()).isEqualTo("usage_error");
        assertThat(task.path("exitCode").asInt()).isEqualTo(2);
        assertThat(task.path("eventCount").asLong()).isZero();
        assertThat(task.path("reason").asText()).contains("no API key");
        assertThat(text(COPIES.get("divider-model").resolve("divider.py"))).isEqualTo(BROKEN_A);
    }

    /** 回到初始样例：坏掉的 divider.py，没有 a.txt、b.txt 和上一次的会话日志。 */
    private static void reset(String name) throws Exception {
        Path copy = COPIES.get(name);
        Files.writeString(copy.resolve("divider.py"), BROKEN_A);
        for (String left : List.of("a.txt", "b.txt")) {
            Files.deleteIfExists(copy.resolve(left));
        }
        for (String folder : List.of(".aicoder")) {
            Path path = copy.resolve(folder);
            if (Files.exists(path)) {
                try (Stream<Path> walk = Files.walk(path)) {
                    for (Path file : walk.sorted(Comparator.reverseOrder()).toList()) {
                        Files.delete(file);
                    }
                }
            }
        }
    }

    /** 文件里的文字；Worker 在 Windows 上写出的是 CRLF，比的是内容不是字节。 */
    private static String text(Path file) throws Exception {
        return read(file).replace("\r\n", "\n");
    }

    private static List<Long> seqs(List<JsonNode> events) {
        return events.stream().map(event -> event.path("seq").asLong()).toList();
    }
}
