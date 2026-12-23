package com.aicoder.server.engine;

import java.util.List;

import com.aicoder.server.task.TaskStatus;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/** 契约核对器：与 {@code aicoder.tests.test_exec.TestReader} 是同一套约定、同一批坏流。 */
class EventStreamVerifierTest {

    private final ObjectMapper json = new ObjectMapper();

    private static String line(int seq, String kind, String payload, String runId) {
        return "{\"schema_version\": 1, \"task_id\": \"task-1\", \"run_id\": \"" + runId + "\", \"seq\": " + seq
                + ", \"kind\": \"" + kind + "\", \"payload\": " + payload + "}";
    }

    private static final String STARTED = line(1, "run_started", "{}", "run-1");
    private static final String SUCCEEDED = line(3, "run_finished", "{\"status\": \"succeeded\"}", "run-1");

    @Test
    void aGoodStreamIsTrustedWhenTheExitCodeAgrees() {
        EventStreamVerifier verifier = new EventStreamVerifier(json);
        assertThat(verifier.accept(STARTED).kind()).isEqualTo(EventStreamVerifier.Kind.EVENT);
        assertThat(verifier.accept(line(2, "model_call", "{}", "run-1")).kind()).isEqualTo(EventStreamVerifier.Kind.EVENT);
        assertThat(verifier.accept(SUCCEEDED).kind()).isEqualTo(EventStreamVerifier.Kind.TERMINAL);
        EventStreamVerifier.Verdict verdict = verifier.verify(0);
        assertThat(verdict.trusted()).isTrue();
        assertThat(verdict.status()).isEqualTo("succeeded");
        assertThat(verdict.problems()).isEmpty();
        assertThat(TaskStatus.fromApiName(verdict.status())).contains(TaskStatus.SUCCEEDED);
        // the same stream with any other exit code is not trusted
        assertThat(verifier.verify(1).code()).isEqualTo(EventStreamVerifier.EXIT_MISMATCH);
    }

    @Test
    void noTerminalStateIsAnInterruptionNotAFailure() {
        EventStreamVerifier verifier = new EventStreamVerifier(json);
        verifier.accept(STARTED);
        assertThat(verifier.accept(line(2, "tool_call", "{}", "run-1")).kind()).isEqualTo(EventStreamVerifier.Kind.EVENT);
        EventStreamVerifier.Verdict verdict = verifier.verify(137);
        assertThat(verdict.trusted()).isFalse();
        assertThat(verdict.status()).isEqualTo("interrupted");
        assertThat(verdict.code()).isEqualTo(EventStreamVerifier.NO_TERMINAL);
        assertThat(verdict.problems()).isEmpty();  // not a broken stream: a run that is not over
    }

    @Test
    void anEmptyStreamHasNoTerminalState() {
        EventStreamVerifier verifier = new EventStreamVerifier(json);
        assertThat(verifier.verify(1).code()).isEqualTo(EventStreamVerifier.NO_TERMINAL);
        assertThat(verifier.verify(1).problems()).containsExactly("no events");
        assertThat(verifier.accept("   ")).isNull();  // a blank line is not an event
    }

    @Test
    void brokenStreamsAreNamedAndNeverTrusted() {
        assertBroken(List.of(STARTED, line(3, "x", "{}", "run-1")), "line 2: seq 3 does not follow 1");
        assertBroken(List.of(line(1, "model_call", "{}", "run-1")), "line 1: first line is model_call, not run_started");
        assertBroken(List.of(STARTED, line(2, "run_finished", "{\"status\": \"failed\"}", "run-1"),
                line(3, "model_call", "{}", "run-1")), "line 3: a line after the terminal state",
                "a terminal state is not the last line");
        assertBroken(List.of(STARTED, line(2, "run_finished", "{\"status\": \"failed\"}", "run-1"),
                line(3, "run_finished", "{\"status\": \"succeeded\"}", "run-1")), "2 terminal states");
        assertBroken(List.of(STARTED, line(2, "x", "{}", "run-2")), "line 2: run_id changed from run-1 to run-2");
        assertBroken(List.of(STARTED, "not json at all"), "line 2: not JSON");
        assertBroken(List.of("{\"schema_version\": 1, \"seq\": 1, \"run_id\": \"r\", \"task_id\": \"t\", \"kind\": \"run_started\", \"payload\": {}}"),
                "line 1: fields");
        assertBroken(List.of(STARTED, "{\"schema_version\": 2, \"task_id\": \"t\", \"run_id\": \"run-1\", \"seq\": 2, \"kind\": \"x\", \"payload\": {}}"),
                "line 2: schema_version 2 is not 1");
        assertBroken(List.of(STARTED, "{\"schema_version\": 1, \"task_id\": \"t\", \"run_id\": \"run-1\", \"seq\": 2, \"kind\": \"run_finished\", \"payload\": {\"status\": \"running\"}}"),
                "terminal status 'running' is not terminal");
    }

    @Test
    void theLineKeepsWhatTheWorkerWrote() {
        EventStreamVerifier verifier = new EventStreamVerifier(json);
        EventStreamVerifier.Line accepted = verifier.accept(STARTED);
        assertThat(verifier.broken()).isFalse();
        assertThat(accepted.raw()).isEqualTo(STARTED);
        assertThat(accepted.runId()).isEqualTo("run-1");
        assertThat(accepted.seq()).isEqualTo(1);
        assertThat(accepted.describe()).isEqualTo("line 1 run_started");
        EventStreamVerifier.Line terminal = verifier.accept(line(2, "run_finished", "{\"status\": \"cancelled\"}", "run-1"));
        assertThat(terminal.describe()).isEqualTo("line 2 run_finished cancelled");
    }

    @Test
    void aBrokenLineStopsTheStoringOfEverythingAfterIt() {
        EventStreamVerifier verifier = new EventStreamVerifier(json);
        verifier.accept(STARTED);
        assertThat(verifier.accept("this is not json").kind()).isEqualTo(EventStreamVerifier.Kind.IGNORED);
        assertThat(verifier.broken()).isTrue();
        // the lines after the break are still checked, so the report is complete — but none of them is an event
        assertThat(verifier.accept(line(2, "model_call", "{}", "run-1")).kind()).isEqualTo(EventStreamVerifier.Kind.IGNORED);
        assertThat(verifier.accept(line(3, "run_finished", "{\"status\": \"succeeded\"}", "run-1")).kind())
                .isEqualTo(EventStreamVerifier.Kind.IGNORED);
        assertThat(verifier.verify(0).code()).isEqualTo(EventStreamVerifier.CONTRACT_BROKEN);
    }

    private void assertBroken(List<String> lines, String... expected) {
        EventStreamVerifier verifier = new EventStreamVerifier(json);
        for (String each : lines) {
            verifier.accept(each);
        }
        EventStreamVerifier.Verdict verdict = verifier.verify(0);
        assertThat(verdict.trusted()).isFalse();
        assertThat(verdict.status()).isEqualTo("interrupted");
        assertThat(verdict.code()).isEqualTo(EventStreamVerifier.CONTRACT_BROKEN);
        for (String problem : expected) {
            assertThat(verdict.problems()).anyMatch(found -> found.contains(problem));
        }
    }
}
