package com.aicoder.server.engine;

import java.util.List;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.stream.Collectors;

import com.aicoder.server.support.FakeServiceTest;
import com.aicoder.server.support.FakeWorkerLauncher;
import com.aicoder.server.support.ServiceTest.Env;
import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * W7-2：并发提交两个样例，另测超过队列容量与未登记路径。
 * 通过条件：任务输出隔离，超容量明确拒绝，未登记路径不启动进程。
 */
class IsolationCapacityTest extends FakeServiceTest {

    static final Env ENV = env(IsolationCapacityTest.class, 2, 1);   // two at once, one waiting
    private static final String GOAL = "fix the divider";

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        ENV.register(registry);
    }

    @Test
    void twoSamplesRunAtOnceAndTheirOutputsStayApart() throws Exception {
        int started = fake.starts();
        CountDownLatch gate = new CountDownLatch(1);  // both workers start before either writes
        fake.behaviour("alpha", session -> {
            session.emit("run_started");
            session.await(gate);
            session.write("out.txt", "written by alpha\n");
            session.emit("tool_result");
            session.finish("succeeded", "checks_passed");
        });
        fake.behaviour("beta", session -> {
            session.emit("run_started");
            session.await(gate);
            session.write("out.txt", "written by beta\n");
            session.emit("tool_result");
            session.finish("succeeded", "checks_passed");
        });
        String a = create("alpha", GOAL, "iso-a").getBody().path("id").asText();
        String b = create("beta", GOAL, "iso-b").getBody().path("id").asText();
        await(a, SOON, task -> "running".equals(task.path("status").asText()));
        await(b, SOON, task -> "running".equals(task.path("status").asText()));
        assertThat(fake.starts() - started).as("really at the same time").isEqualTo(2);
        gate.countDown();
        awaitTerminal(a, EVENTUALLY);
        awaitTerminal(b, EVENTUALLY);

        // the files: each sample holds what its own worker wrote — same name, different content
        assertThat(read(ENV.root.resolve("ws-alpha/out.txt"))).isEqualTo("written by alpha\n");
        assertThat(read(ENV.root.resolve("ws-beta/out.txt"))).isEqualTo("written by beta\n");

        // the events: each task's log holds its own run, and nothing of the other's
        String runA = "run-fake-" + a.substring(0, 8);
        String runB = "run-fake-" + b.substring(0, 8);
        assertThat(runIds(dbEvents(a))).containsExactly(runA);
        assertThat(runIds(dbEvents(b))).containsExactly(runB);
        assertThat(fake.session(a).workspace()).isEqualTo("alpha");
        assertThat(fake.session(b).workspace()).isEqualTo("beta");
        assertThat(task(a).path("workspace").asText()).isEqualTo("alpha");
        assertThat(task(b).path("workspace").asText()).isEqualTo("beta");
    }

    @Test
    void aFullQueueRefusesATaskOutrightAndLeavesNothingBehind() throws Exception {
        int started = fake.starts();
        CountDownLatch gate = new CountDownLatch(1);
        for (String workspace : List.of("alpha", "beta", "gamma")) {
            fake.behaviour(workspace, FakeWorkerLauncher.gated(gate));
        }
        String first = create("alpha", GOAL, "cap-1").getBody().path("id").asText();
        String second = create("beta", GOAL, "cap-2").getBody().path("id").asText();
        String waiting = create("gamma", GOAL, "cap-3").getBody().path("id").asText();
        await(first, SOON, task -> "running".equals(task.path("status").asText()));
        await(second, SOON, task -> "running".equals(task.path("status").asText()));
        assertThat(task(waiting).path("status").asText()).isEqualTo("queued");

        ResponseEntity<JsonNode> refused = create("delta", GOAL, "cap-4");
        assertThat(refused.getStatusCode().value()).as("too many requests").isEqualTo(429);
        assertThat(refused.getBody().path("error").asText()).isEqualTo("queue_full");
        assertThat(refused.getBody().path("details").path("capacity").asInt()).isEqualTo(3);
        assertThat(count("SELECT COUNT(*) FROM tasks WHERE idempotency_key = ?", "cap-4"))
                .as("a refused request leaves no task behind").isZero();
        assertThat(fake.starts() - started).as("two running, the third still waiting").isEqualTo(2);

        gate.countDown();
        awaitTerminal(first, EVENTUALLY);
        awaitTerminal(second, EVENTUALLY);
        awaitTerminal(waiting, EVENTUALLY);
        assertThat(create("delta", GOAL, "cap-4").getStatusCode().value())
                .as("the same request is accepted once there is room").isEqualTo(201);
    }

    @Test
    void anUnregisteredWorkspaceIsRefusedAndStartsNothing() {
        int started = fake.starts();
        long rows = count("SELECT COUNT(*) FROM tasks");
        List<String> notRegistered = List.of("no-such", "../ws-alpha", "C:/Windows", "\\\\server\\share", "/tmp",
                "ws-alpha;del *", "ALPHA");
        for (String bad : notRegistered) {
            ResponseEntity<JsonNode> refused = create(bad, GOAL, "bad-" + Math.abs(bad.hashCode()));
            assertThat(refused.getStatusCode().value()).as("workspace '%s'", bad).isEqualTo(400);
            assertThat(refused.getBody().path("error").asText()).as("workspace '%s'", bad)
                    .isEqualTo("unknown_workspace");
        }
        // a goal is the other thing a request cannot leave out
        assertThat(post("/tasks", java.util.Map.of("workspace", "alpha", "goal", "  ", "idempotencyKey", "blank"))
                .getStatusCode().value()).isEqualTo(400);
        assertThat(create("alpha", "-rf", "dash").getStatusCode().value()).isEqualTo(400);
        assertThat(create("", GOAL, "empty").getStatusCode().value()).isEqualTo(400);
        assertThat(fake.starts() - started).isZero();
        assertThat(count("SELECT COUNT(*) FROM tasks")).as("no task was made").isEqualTo(rows);
    }

    @Test
    void aWorkspaceHoldsOneActiveTask() throws Exception {
        CountDownLatch gate = new CountDownLatch(1);
        fake.behaviour("alpha", FakeWorkerLauncher.gated(gate));
        String first = create("alpha", GOAL, "hold-1").getBody().path("id").asText();
        await(first, SOON, task -> "running".equals(task.path("status").asText()));

        ResponseEntity<JsonNode> second = create("alpha", GOAL, "hold-2");
        assertThat(second.getStatusCode().value()).isEqualTo(409);
        assertThat(second.getBody().path("error").asText()).isEqualTo("workspace_busy");
        ResponseEntity<JsonNode> replay = create("alpha", GOAL, "hold-1");
        assertThat(replay.getStatusCode().value()).as("the same request is still a replay").isEqualTo(200);
        assertThat(create("beta", GOAL, "hold-3").getStatusCode().value()).as("another sample is fine").isEqualTo(201);

        gate.countDown();
        awaitTerminal(first, EVENTUALLY);
        assertThat(create("alpha", GOAL, "hold-2").getStatusCode().value())
                .as("once the first one ended the sample is free again").isEqualTo(201);
    }

    private Set<String> runIds(List<JsonNode> events) {
        return events.stream().map(event -> event.path("run_id").asText()).collect(Collectors.toSet());
    }
}
