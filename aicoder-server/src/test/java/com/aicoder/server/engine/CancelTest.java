package com.aicoder.server.engine;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.CountDownLatch;

import com.aicoder.server.support.FakeServiceTest;
import com.aicoder.server.support.FakeWorkerLauncher;
import com.aicoder.server.support.ServiceTest.Env;
import com.aicoder.server.task.TaskEvent;
import com.aicoder.server.task.TaskRepository.Outcome;
import com.aicoder.server.task.TaskStatus;
import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * W7-4：分别取消排队与执行中任务，注入迟到成功事件。
 * 通过条件：前者不启动，后者清理所属进程后确认取消，之后无新写入，终态不被覆盖。
 */
class CancelTest extends FakeServiceTest {

    static final Env ENV = env(CancelTest.class);   // one worker at a time, two waiting
    private static final String GOAL = "fix the divider";

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        ENV.register(registry);
    }

    @Test
    void cancellingAQueuedTaskStartsNothing() throws Exception {
        int started = fake.starts();
        CountDownLatch gate = new CountDownLatch(1);
        fake.behaviour("alpha", FakeWorkerLauncher.gated(gate));
        String running = create("alpha", GOAL, "q-1").getBody().path("id").asText();
        await(running, SOON, task -> "running".equals(task.path("status").asText()));
        String queued = create("beta", GOAL, "q-2").getBody().path("id").asText();
        assertThat(task(queued).path("status").asText()).isEqualTo("queued");

        ResponseEntity<JsonNode> response = cancel(queued);
        assertThat(response.getStatusCode().value()).isEqualTo(200);
        assertThat(response.getBody().path("status").asText()).isEqualTo("cancelled");
        assertThat(response.getBody().path("finishReason").asText()).isEqualTo("cancelled_before_start");
        assertThat(response.getBody().path("workerPid").isNull()).isTrue();

        // the pool has room again; the task in front runs to its end; the cancelled one is never picked up
        gate.countDown();
        awaitTerminal(running, EVENTUALLY);
        sleep(Duration.ofSeconds(1));
        assertThat(fake.starts() - started).isEqualTo(1);
        assertThat(fake.session(queued)).isNull();
        JsonNode after = task(queued);
        assertThat(after.path("status").asText()).isEqualTo("cancelled");
        assertThat(after.path("eventCount").asLong()).isZero();
        assertThat(after.path("version").asLong()).isEqualTo(response.getBody().path("version").asLong());
        assertThat(count("SELECT COUNT(*) FROM task_events WHERE task_id = ?", queued)).isZero();
        assertThat(create("beta", GOAL, "q-3").getStatusCode().value())
                .as("the place it held in the queue was given back").isEqualTo(201);
    }

    @Test
    void cancellingARunningTaskEndsItsWorkerAndThenConfirmsTheCancel() throws Exception {
        fake.behaviour("alpha", FakeWorkerLauncher.STUBBORN);   // it ignores the stop file: only the kill ends it
        String id = create("alpha", GOAL, "r-1").getBody().path("id").asText();
        Path heartbeat = ENV.root.resolve("ws-alpha/heartbeat.txt");
        await(id, SOON, task -> Files.exists(heartbeat) && "running".equals(task.path("status").asText()));

        long started = System.nanoTime();
        ResponseEntity<JsonNode> response = cancel(id);
        assertThat(response.getStatusCode().value()).isEqualTo(200);
        JsonNode cancelled = response.getBody();
        assertThat(cancelled.path("status").asText()).as("settled when the answer comes back").isEqualTo("cancelled");
        assertThat(cancelled.path("finishReason").asText()).isEqualTo("cancelled_by_user");
        assertThat(cancelled.path("reason").asText()).contains("已结束它的进程树");
        assertThat(Duration.ofNanos(System.nanoTime() - started)).as("the grace period was waited for")
                .isGreaterThanOrEqualTo(Duration.ofMillis(900));
        assertThat(fake.session(id).stopRequested()).as("normal stop was asked first").isTrue();
        assertThat(fake.session(id).killed()).as("then the process was ended").isTrue();
        assertThat(fake.session(id).isAlive()).isFalse();

        // after the cancel is confirmed nothing is written any more — not to the workspace, not to the event log
        String digest = sha256(heartbeat);
        long events = count("SELECT COUNT(*) FROM task_events WHERE task_id = ?", id);
        sleep(Duration.ofSeconds(2));
        assertThat(sha256(heartbeat)).as("the workspace").isEqualTo(digest);
        JsonNode later = task(id);
        assertThat(later.path("eventCount").asLong()).as("the event log").isEqualTo(events);
        assertThat(later.path("status").asText()).isEqualTo("cancelled");
        assertThat(later.path("version").asLong()).isEqualTo(cancelled.path("version").asLong());
        assertThat(later.path("lateEventsDropped").asLong()).isZero();
        assertThat(count("SELECT COUNT(*) FROM task_events WHERE task_id = ? AND kind = 'run_finished'", id)).isZero();
    }

    @Test
    void aSuccessThatArrivesAfterTheCancelIsNotAccepted() throws Exception {
        fake.behaviour("alpha", FakeWorkerLauncher.LATE_SUCCESS);
        String id = create("alpha", GOAL, "late-1").getBody().path("id").asText();
        await(id, SOON, task -> Files.exists(ENV.root.resolve("ws-alpha/a.txt")));
        int before = fake.session(id).emitted();

        ResponseEntity<JsonNode> response = cancel(id);
        assertThat(response.getStatusCode().value()).isEqualTo(200);
        JsonNode task = response.getBody();
        assertThat(fake.session(id).exitCode()).as("the worker said it succeeded and left normally").isZero();
        assertThat(fake.session(id).emitted()).isEqualTo(before + 1);   // its run_finished did go on the wire
        assertThat(task.path("status").asText()).isEqualTo("cancelled");
        assertThat(task.path("finishReason").asText()).isEqualTo("cancelled_by_user");
        assertThat(task.path("lateEventsDropped").asLong()).isEqualTo(1);
        assertThat(task.path("lastLateEvent").asText()).contains("run_finished").contains("succeeded");
        assertThat(task.path("result").isNull()).as("a result nobody accepted").isTrue();
        assertThat(count("SELECT COUNT(*) FROM task_events WHERE task_id = ? AND kind = 'run_finished'", id))
                .as("the late line is not an event").isZero();
        assertThat(task(id).path("status").asText()).isEqualTo("cancelled");
    }

    @Test
    void theDatabaseItselfRefusesALateSuccessLine() throws Exception {
        fake.behaviour("alpha", FakeWorkerLauncher.STUBBORN);
        String id = create("alpha", GOAL, "db-1").getBody().path("id").asText();
        await(id, SOON, task -> "running".equals(task.path("status").asText()));
        JsonNode cancelled = cancel(id).getBody();
        long version = cancelled.path("version").asLong();
        String line = "{\"schema_version\": 1, \"task_id\": \"task-x\", \"run_id\": \"run-late\", \"seq\": 99, "
                + "\"kind\": \"run_finished\", \"payload\": {\"status\": \"succeeded\", \"finish_reason\": \"checks_passed\"}}";
        TaskEvent late = new TaskEvent("run-late", 99, id, "run_finished", line, Instant.now());
        Outcome success = new Outcome(TaskStatus.SUCCEEDED, "checks_passed", "late", 0, "{}", null);

        // a reader thread that still holds the line after the task ended
        assertThat(repository.appendEvent(late)).isFalse();
        // a writer that read the task before the cancel (old version), or one that names the state it is in now
        assertThat(repository.finish(id, TaskStatus.RUNNING, success, version - 1, late)).isFalse();
        assertThat(repository.finish(id, TaskStatus.CANCELLING, success, version, late)).isFalse();
        assertThat(repository.finish(id, TaskStatus.CANCELLED, success, version, late)).isFalse();
        assertThat(repository.move(id, TaskStatus.CANCELLED, TaskStatus.SUCCEEDED, version, "checks_passed", "late"))
                .isFalse();

        JsonNode after = task(id);
        assertThat(after.path("status").asText()).isEqualTo("cancelled");
        assertThat(after.path("version").asLong()).isEqualTo(version);
        assertThat(after.path("eventCount").asLong()).isEqualTo(cancelled.path("eventCount").asLong());
    }

    @Test
    void aFinishedTaskCannotBeCancelledAndAnUnknownOneIsNotFound() throws Exception {
        String id = create("alpha", GOAL, "f-1").getBody().path("id").asText();
        awaitTerminal(id, EVENTUALLY);
        ResponseEntity<JsonNode> response = cancel(id);
        assertThat(response.getStatusCode().value()).isEqualTo(409);
        assertThat(response.getBody().path("error").asText()).isEqualTo("already_finished");
        assertThat(task(id).path("status").asText()).isEqualTo("succeeded");
        assertThat(cancel("no-such-task").getStatusCode().value()).isEqualTo(404);
    }
}
