package com.aicoder.server.engine;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.stream.LongStream;

import com.aicoder.server.support.FakeServiceTest;
import com.aicoder.server.support.FakeWorkerLauncher;
import com.aicoder.server.support.ServiceTest.Env;
import com.aicoder.server.support.ServiceTest.Subscriber;
import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Test;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * W7-3：收到第 3 条事件后断线，凭最后序号重连。
 * 通过条件：应用去重后与数据库事件序列一致，无缺口且终态一次。
 */
class SseResumeTest extends FakeServiceTest {

    static final Env ENV = env(SseResumeTest.class);
    private static final String GOAL = "fix the divider";

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        ENV.register(registry);
    }

    @Test
    void reconnectAfterTheThirdEventResumesWithoutGapsOrRepeats() throws Exception {
        CountDownLatch gate = new CountDownLatch(1);
        try {
            fake.behaviour("alpha", FakeWorkerLauncher.gated(gate));
            String id = create("alpha", GOAL, "sse-1").getBody().path("id").asText();
            // the first three events are in the database; the worker is held right after them
            await(id, SOON, task -> task.path("lastSeq").asLong() >= 3);

            Subscriber first = subscribe(id);
            List<Subscriber.Event> before = List.of(first.next(SOON), first.next(SOON), first.next(SOON));
            assertThat(seqs(before)).containsExactly(1L, 2L, 3L);
            assertThat(before.get(2).id()).isEqualTo("3");
            assertThat(before.get(2).event()).isEqualTo("model_call");
            first.close();   // the line drops

            // reconnect, with the id of the last event that arrived, while the worker is still held
            Subscriber second = subscribe(id, before.get(2).id());
            gate.countDown();
            List<Subscriber.Event> after = second.readToEnd();

            // what the application has after deduplicating, against what the database holds
            Set<Long> merged = new LinkedHashSet<>(seqs(before));
            merged.addAll(seqs(after));
            List<Long> database = dbEvents(id).stream().map(event -> event.path("seq").asLong()).toList();
            assertThat(merged).containsExactlyElementsOf(database);
            assertThat(database).as("no gaps").containsExactlyElementsOf(
                    LongStream.rangeClosed(1, database.size()).boxed().toList());
            assertThat(seqs(after).get(0)).as("the replay starts after the last one that arrived").isEqualTo(4L);
            assertThat(after).extracting(Subscriber.Event::kind)
                    .containsExactly("tool_call", "tool_result", "run_finished");

            // the terminal state came once in all, and it was the last
            List<Subscriber.Event> all = new ArrayList<>(before);
            all.addAll(after);
            assertThat(all).extracting(Subscriber.Event::kind).containsExactly(
                    "run_started", "budget_updated", "model_call", "tool_call", "tool_result", "run_finished");
            assertThat(task(id).path("status").asText()).isEqualTo("succeeded");
        } finally {
            gate.countDown();
        }
    }

    @Test
    void aLateReconnectReplaysWhatWasMissedAndThenEnds() throws Exception {
        CountDownLatch gate = new CountDownLatch(1);
        try {
            fake.behaviour("alpha", FakeWorkerLauncher.gated(gate));
            String id = create("alpha", GOAL, "sse-2").getBody().path("id").asText();
            await(id, SOON, task -> task.path("lastSeq").asLong() >= 1);
            Subscriber early = subscribe(id);
            assertThat(early.next(SOON).id()).isEqualTo("1");
            early.close();
            gate.countDown();
            JsonNode task = awaitTerminal(id, EVENTUALLY);
            long total = task.path("eventCount").asLong();

            // the task is long over: ?after= gives exactly what was missed, then the stream ends
            assertThat(seqs(subscribeAfter(id, 1).readToEnd()))
                    .containsExactlyElementsOf(LongStream.rangeClosed(2, total).boxed().toList());
            // from the beginning: everything, once
            assertThat(seqs(subscribe(id).readToEnd()))
                    .containsExactlyElementsOf(LongStream.rangeClosed(1, total).boxed().toList());
            assertThat(seqs(subscribe(id, String.valueOf(total)).readToEnd())).as("nothing left to send").isEmpty();
        } finally {
            gate.countDown();
        }
    }

    @Test
    void anUnknownTaskAndABadCursorAreErrorsInJson() {
        assertThat(get("/tasks/no-such-task/events").getStatusCode().value()).isEqualTo(404);
        assertThat(get("/tasks/no-such-task/events").getBody().path("error").asText()).isEqualTo("unknown_task");
        assertThat(get("/tasks/x/events?after=-1").getStatusCode().value()).isEqualTo(400);
        assertThat(get("/tasks/x/events").getStatusCode().value()).isEqualTo(404);
    }

    private List<Long> seqs(List<Subscriber.Event> events) throws Exception {
        List<Long> seqs = new ArrayList<>();
        for (Subscriber.Event event : events) {
            seqs.add(event.seq());
        }
        return seqs;
    }
}
