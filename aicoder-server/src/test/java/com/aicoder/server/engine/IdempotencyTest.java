package com.aicoder.server.engine;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import com.aicoder.server.support.FakeServiceTest;
import com.aicoder.server.support.ServiceTest.Env;
import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * W7-1：并发 10 个同幂等键同内容请求，再以同键提交不同内容。
 * 通过条件：同内容只产生一个任务和一个 Worker，不同内容返回冲突。
 */
class IdempotencyTest extends FakeServiceTest {

    static final Env ENV = env(IdempotencyTest.class);
    private static final String GOAL = "divider.py 的 divide(a, b) 没有参数校验。";

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        ENV.register(registry);
    }

    @Test
    void tenIdenticalRequestsAtOnceMakeOneTaskAndStartOneWorker() throws Exception {
        int started = fake.starts();
        ExecutorService pool = Executors.newFixedThreadPool(10);
        CountDownLatch go = new CountDownLatch(1);
        List<Future<ResponseEntity<JsonNode>>> sent = new ArrayList<>();
        for (int i = 0; i < 10; i++) {
            sent.add(pool.submit(() -> {
                go.await();
                return create("alpha", GOAL, "same-key");
            }));
        }
        go.countDown();
        List<ResponseEntity<JsonNode>> answers = new ArrayList<>();
        for (Future<ResponseEntity<JsonNode>> future : sent) {
            answers.add(future.get(30, TimeUnit.SECONDS));
        }
        pool.shutdownNow();

        Set<String> ids = new HashSet<>();
        answers.forEach(answer -> ids.add(answer.getBody().path("id").asText()));
        assertThat(ids).as("every answer names the same task").hasSize(1);
        String id = ids.iterator().next();
        assertThat(answers.stream().filter(answer -> answer.getStatusCode().value() == 201).count())
                .as("created once").isEqualTo(1);
        assertThat(answers.stream().filter(answer -> answer.getStatusCode().value() == 200
                && "true".equals(answer.getHeaders().getFirst("Idempotent-Replay"))).count())
                .as("replayed nine times").isEqualTo(9);

        JsonNode task = awaitTerminal(id, EVENTUALLY);
        assertThat(task.path("status").asText()).isEqualTo("succeeded");
        assertThat(fake.starts() - started).as("one worker").isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM tasks WHERE idempotency_key = ?", "same-key")).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM task_events WHERE task_id = ?", id))
                .isEqualTo(task.path("eventCount").asLong()).isGreaterThan(0);
        assertThat(count("SELECT COUNT(DISTINCT run_id) FROM task_events WHERE task_id = ?", id)).isEqualTo(1);
    }

    @Test
    void theSameKeyWithADifferentRequestIsAConflictAndStartsNothing() throws Exception {
        ResponseEntity<JsonNode> first = create("alpha", "fix divide", "key-2");
        assertThat(first.getStatusCode().value()).isEqualTo(201);
        assertThat(first.getHeaders().getFirst("Location")).isEqualTo("/tasks/" + first.getBody().path("id").asText());
        String id = first.getBody().path("id").asText();
        awaitTerminal(id, EVENTUALLY);
        int started = fake.starts();
        long rows = count("SELECT COUNT(*) FROM tasks");

        ResponseEntity<JsonNode> otherGoal = create("alpha", "fix remainder instead", "key-2");
        assertThat(otherGoal.getStatusCode().value()).isEqualTo(409);
        assertThat(otherGoal.getBody().path("error").asText()).isEqualTo("idempotency_key_conflict");
        assertThat(otherGoal.getBody().path("details").path("taskId").asText()).isEqualTo(id);

        ResponseEntity<JsonNode> otherWorkspace = create("beta", "fix divide", "key-2");
        assertThat(otherWorkspace.getStatusCode().value()).as("another workspace is another request").isEqualTo(409);

        ResponseEntity<JsonNode> sameAgain = create("alpha", "fix divide", "key-2");
        assertThat(sameAgain.getStatusCode().value()).as("the same request again is a replay").isEqualTo(200);
        assertThat(sameAgain.getBody().path("id").asText()).isEqualTo(id);

        assertThat(fake.starts()).as("nothing else was started").isEqualTo(started);
        assertThat(count("SELECT COUNT(*) FROM tasks")).as("no second task row").isEqualTo(rows);
    }

    @Test
    void theKeyMayComeFromTheHeaderAndIsOtherwiseRequired() {
        ResponseEntity<JsonNode> byHeader = createWithHeader("gamma", "fix divide", "header-key");
        assertThat(byHeader.getStatusCode().value()).isEqualTo(201);
        String id = byHeader.getBody().path("id").asText();

        ResponseEntity<JsonNode> byBody = create("gamma", "fix divide", "header-key");
        assertThat(byBody.getStatusCode().value()).as("the same key in the body replays").isEqualTo(200);
        assertThat(byBody.getBody().path("id").asText()).isEqualTo(id);

        ResponseEntity<JsonNode> noKey = post("/tasks", java.util.Map.of("workspace", "gamma", "goal", "fix divide"));
        assertThat(noKey.getStatusCode().value()).isEqualTo(400);
        assertThat(noKey.getBody().path("error").asText()).isEqualTo("missing_idempotency_key");
    }
}
