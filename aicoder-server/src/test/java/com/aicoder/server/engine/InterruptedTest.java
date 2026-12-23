package com.aicoder.server.engine;

import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;

import com.aicoder.server.support.FakeServiceTest;
import com.aicoder.server.support.FakeWorkerLauncher;
import com.aicoder.server.support.Sleeper;
import com.aicoder.server.support.ServiceTest.Env;
import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * W7-5：强制结束 Worker 或重启 Java 服务。
 * 通过条件：无可信终态时标记 interrupted，禁止自动重新提交。查询可见最后事件与原因。
 */
class InterruptedTest extends FakeServiceTest {

    static final Env ENV = env(InterruptedTest.class);
    private static final String GOAL = "fix the divider";

    @Autowired
    private TaskLifecycle lifecycle;

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        ENV.register(registry);
    }

    @Test
    void aWorkerThatEndsWithoutATerminalStateIsInterruptedAndNotResubmitted() throws Exception {
        fake.behaviour("alpha", FakeWorkerLauncher.DIES);   // two events, then nothing: no terminal state
        int started = fake.starts();
        long rows = count("SELECT COUNT(*) FROM tasks WHERE workspace = 'alpha'");
        String id = create("alpha", GOAL, "i-1").getBody().path("id").asText();
        JsonNode task = awaitTerminal(id, EVENTUALLY);

        assertThat(task.path("status").asText()).isEqualTo("interrupted");
        assertThat(task.path("finishReason").asText()).isEqualTo("no_terminal_state");
        assertThat(task.path("exitCode").asInt()).isEqualTo(1);
        // the query shows the last event and the reason
        assertThat(task.path("lastSeq").asLong()).isEqualTo(2);
        assertThat(task.path("lastEventKind").asText()).isEqualTo("tool_call");
        assertThat(task.path("eventCount").asLong()).isEqualTo(2);
        assertThat(task.path("reason").asText()).contains("退出码 1").contains("第 2 条").contains("没有可信终态")
                .contains("不会自动重新提交");
        assertThat(task.path("result").isNull()).isTrue();
        assertThat(dbEvents(id)).extracting(event -> event.path("kind").asText())
                .containsExactly("run_started", "tool_call");

        // and it stays that way: the task is not submitted again
        sleep(Duration.ofSeconds(2));
        assertThat(fake.starts() - started).isEqualTo(1);
        JsonNode later = task(id);
        assertThat(later.path("version").asLong()).isEqualTo(task.path("version").asLong());
        assertThat(later.path("eventCount").asLong()).isEqualTo(2);
        assertThat(count("SELECT COUNT(*) FROM tasks WHERE workspace = 'alpha'")).isEqualTo(rows + 1);
    }

    @Test
    void aStreamThatBreaksTheContractIsNotTrusted() throws Exception {
        fake.behaviour("alpha", session -> {   // a gap in the numbering, then a success
            session.emit("run_started");
            session.emit("model_call");
            session.emitRaw(session.envelope(4, "tool_result", "{}"));
            session.finish("succeeded", "checks_passed");
        });
        String id = create("alpha", GOAL, "i-2").getBody().path("id").asText();
        JsonNode task = awaitTerminal(id, EVENTUALLY);
        assertThat(task.path("status").asText()).isEqualTo("interrupted");
        assertThat(task.path("finishReason").asText()).isEqualTo("stream_contract_broken");
        assertThat(task.path("reason").asText()).contains("seq 4 does not follow 2");
        assertThat(task.path("result").isNull()).isTrue();
        assertThat(task.path("exitCode").asInt()).isEqualTo(0);   // the process itself ended normally
        // what was trustworthy is there; what came after the break is not
        assertThat(dbEvents(id)).extracting(event -> event.path("seq").asLong()).containsExactly(1L, 2L);
    }

    @Test
    void anExitCodeThatDisagreesWithTheTerminalStateIsNotTrusted() throws Exception {
        fake.behaviour("alpha", session -> {   // says succeeded, leaves with 1
            session.emit("run_started");
            session.finish("succeeded", "checks_passed");
            session.end(1);
        });
        String id = create("alpha", GOAL, "i-3").getBody().path("id").asText();
        JsonNode task = awaitTerminal(id, EVENTUALLY);
        assertThat(task.path("status").asText()).isEqualTo("interrupted");
        assertThat(task.path("finishReason").asText()).isEqualTo("exit_code_mismatch");
        assertThat(task.path("reason").asText()).contains("exit code 1 does not match the terminal state succeeded");
        assertThat(task.path("result").isNull()).isTrue();
        assertThat(count("SELECT COUNT(*) FROM task_events WHERE task_id = ? AND kind = 'run_finished'", id)).isZero();
    }

    @Test
    void afterARestartWhatWasLeftIsInterruptedAndAnOrphanedWorkerIsEnded() throws Exception {
        int startedBefore = fake.starts();
        // what a previous instance left behind when it died
        Process orphan = new ProcessBuilder(Sleeper.javaBin(), "-cp", Sleeper.testClasspath(),
                Sleeper.class.getName(), "60").start();
        ProcessHandle orphanHandle = orphan.toHandle();
        Instant orphanStart = orphanHandle.info().startInstant().orElseThrow();
        Process gone = new ProcessBuilder(Sleeper.javaBin(), "-cp", Sleeper.testClasspath(),
                Sleeper.class.getName(), "60").start();
        Instant goneStart = gone.toHandle().info().startInstant().orElseThrow();
        long gonePid = gone.pid();
        gone.destroyForcibly();
        gone.waitFor();
        long somebodyElse = ProcessHandle.current().pid();   // a pid that is alive, but is not the worker we started

        String running = leftover("left-running", "RUNNING", orphanHandle.pid(), orphanStart);
        String dead = leftover("left-dead", "RUNNING", gonePid, goneStart);
        String reused = leftover("left-reused", "RUNNING", somebodyElse, Instant.now().minus(Duration.ofHours(1)));
        String cancelling = leftover("left-cancelling", "CANCELLING", gonePid, goneStart);
        String queued = leftover("left-queued", "QUEUED", null, null);
        assertThat(count("SELECT COUNT(*) FROM tasks WHERE status IN ('QUEUED', 'RUNNING', 'CANCELLING')"))
                .as("the rows still say so").isEqualTo(5);

        lifecycle.recover();

        for (String id : List.of(running, dead, reused, cancelling, queued)) {
            JsonNode task = task(id);
            assertThat(task.path("status").asText()).as(id).isEqualTo("interrupted");
            assertThat(task.path("finishReason").asText()).isEqualTo("service_restarted");
            assertThat(task.path("terminal").asBoolean()).isTrue();
            assertThat(task.path("reason").asText()).contains("服务重启").contains("不会自动重新提交");
        }
        assertThat(task(running).path("reason").asText()).contains("Worker 进程还在运行，已结束它");
        assertThat(task(dead).path("reason").asText()).doesNotContain("已结束它");
        assertThat(task(queued).path("reason").asText()).contains("还在排队");
        assertThat(task(queued).path("workerPid").isNull()).isTrue();

        assertThat(FakeWorkerLauncher.eventually(SOON, () -> !orphanHandle.isAlive()))
                .as("the worker the old instance started is ended").isTrue();
        assertThat(ProcessHandle.current().isAlive()).as("a pid that is not ours is left alone").isTrue();
        assertThat(fake.starts() - startedBefore).as("nothing was submitted again").isZero();
        assertThat(count("SELECT COUNT(*) FROM tasks WHERE workspace_slot IS NOT NULL"))
                .as("every workspace is free again").isZero();

        // a second pass changes nothing: there is nothing left to recover
        List<Long> versions = List.of(running, dead, reused, cancelling, queued).stream()
                .map(id -> task(id).path("version").asLong()).toList();
        lifecycle.recover();
        assertThat(List.of(running, dead, reused, cancelling, queued).stream()
                .map(id -> task(id).path("version").asLong()).toList()).isEqualTo(versions);
    }

    /** 一个上次的服务留下的任务行：未结束，带着它记下的进程号。 */
    private String leftover(String key, String status, Long pid, Instant startedAt) {
        String id = UUID.randomUUID().toString().replace("-", "");
        jdbc.update("INSERT INTO tasks (id, idempotency_key, request_hash, workspace, goal, status, version, "
                        + "workspace_slot, created_at, started_at, worker_pid, worker_started_at) "
                        + "VALUES (?, ?, ?, 'alpha', 'left by the previous instance', ?, 3, ?, ?, ?, ?, ?)",
                id, key, "h".repeat(64), status, id, Timestamp.from(Instant.now().minusSeconds(60)),
                startedAt == null ? null : OffsetDateTime.ofInstant(startedAt.minusSeconds(5), ZoneOffset.UTC),
                pid, startedAt == null ? null : OffsetDateTime.ofInstant(startedAt, ZoneOffset.UTC));
        return id;
    }
}
