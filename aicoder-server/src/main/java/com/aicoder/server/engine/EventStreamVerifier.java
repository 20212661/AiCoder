package com.aicoder.server.engine;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * Worker 标准输出的契约核对（与 {@code aicoder.exec_io.read_exec_output} 同一套约定）。
 * 逐行检查，也在进程退出后给出整条流的结论。
 *
 * <p>契约：字段固定且顺序固定；{@code schema_version} 是 1；{@code seq} 第一行是 1（或更大），
 * 之后逐行加一；{@code run_id} 全程不变；第一行是 {@code run_started}；最后一行是唯一一条
 * {@code run_finished}，它的状态是终态；退出码与那个状态对应。任何一条不成立，这条流里
 * 就没有可信终态——按“中断”处理，不从流里反推状态。
 */
public final class EventStreamVerifier {

    public static final List<String> ENVELOPE = List.of("schema_version", "task_id", "run_id", "seq", "kind", "payload");
    public static final String STARTED = "run_started";
    public static final String TERMINAL = "run_finished";
    public static final int SCHEMA_VERSION = 1;
    public static final Set<String> TERMINAL_STATUSES = Set.of(
            "succeeded", "failed", "blocked", "unverified", "budget_exhausted", "cancelled");

    /** {@code aicoder.exec_io.EXIT_CODES}：只有 succeeded 是 0；2 是“什么都没跑”。 */
    public static final Map<String, Integer> EXIT_CODES = Map.of(
            "succeeded", 0, "failed", 1, "usage", 2, "blocked", 3, "unverified", 4, "budget_exhausted", 5,
            "cancelled", 6);

    public static final String USAGE_EXIT = "usage";

    /** 这一行怎么处理：存起来（EVENT）、先暂存等进程退出（TERMINAL）、不存（IGNORED）。 */
    public enum Kind { EVENT, TERMINAL, IGNORED }

    /** 一行的核对结果；{@code raw} 是 Worker 写的那一行，原样留着。 */
    public record Line(Kind kind, String runId, long seq, String name, JsonNode event, String raw) {
        static final Line NONE = new Line(Kind.IGNORED, "", -1, "", null, "");

        /** 给人看的说明，用在“迟到的事件”记录里。 */
        public String describe() {
            JsonNode payload = event == null ? null : event.path("payload");
            String status = payload == null ? "" : payload.path("status").asText("");
            return "line " + seq + " " + name + (status.isBlank() ? "" : " " + status);
        }
    }

    /**
     * 整条流的结论。{@code trusted} 为 true 时 {@code status} 是 Python 的有效终态；
     * 否则 {@code status} 是 {@code interrupted}，{@code code} 是原因码，{@code problems} 是具体哪一条不成立。
     */
    public record Verdict(boolean trusted, String status, String finishReason, String reasonText, JsonNode terminal,
                          String code, List<String> problems) {
    }

    public static final String NO_TERMINAL = "no_terminal_state";
    public static final String CONTRACT_BROKEN = "stream_contract_broken";
    public static final String EXIT_MISMATCH = "exit_code_mismatch";

    private final ObjectMapper json;
    private final List<String> problems = new ArrayList<>();
    private JsonNode terminal;
    private int terminalLines;
    private long lines;
    private boolean sawLine;
    private long previousSeq;
    private String runId = "";
    private String lastKind = "";

    public EventStreamVerifier(ObjectMapper json) {
        this.json = json;
    }

    /** 核对一行；空行返回 null。流已经断了契约时，之后的行只计数、一律不认。 */
    public Line accept(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        long number = ++lines;
        if (broken()) {
            return Line.NONE;
        }
        JsonNode event;
        try {
            event = json.readTree(raw);
        } catch (JsonProcessingException e) {
            return problem(number, List.of("not JSON: " + quote(raw)));
        }
        if (event == null || !event.isObject()) {
            return problem(number, List.of("not an object"));
        }
        List<String> faults = new ArrayList<>();
        List<String> fields = new ArrayList<>();
        event.fieldNames().forEachRemaining(fields::add);
        if (!fields.equals(ENVELOPE)) {
            faults.add("fields " + fields + " are not " + ENVELOPE);
        }
        JsonNode version = event.path("schema_version");
        if (!version.isIntegralNumber() || version.intValue() != SCHEMA_VERSION) {
            faults.add("schema_version " + version + " is not " + SCHEMA_VERSION);
        }
        long seq = -1;
        JsonNode seqNode = event.path("seq");
        if (!seqNode.isIntegralNumber()) {
            faults.add("seq " + seqNode + " is not an integer");
        } else {
            seq = seqNode.longValue();
            if (sawLine ? seq != previousSeq + 1 : seq < 1) {
                faults.add("seq " + seq + " does not follow " + previousSeq);
            } else {
                previousSeq = seq;
            }
        }
        String run = event.path("run_id").asText("");
        String kind = event.path("kind").asText("");
        if (!sawLine) {
            runId = run;
        } else if (!run.equals(runId)) {
            faults.add("run_id changed from " + runId + " to " + run);
        }
        if (!sawLine && !STARTED.equals(kind)) {
            faults.add("first line is " + kind + ", not " + STARTED);
        }
        sawLine = true;
        lastKind = kind;
        if (TERMINAL.equals(kind)) {
            terminalLines++;
            if (terminalLines > 1) {
                faults.add(terminalLines + " terminal states");
            } else {
                terminal = event;
            }
        } else if (terminalLines > 0) {
            faults.add("a line after the terminal state");
        }
        if (!faults.isEmpty()) {
            return problem(number, faults);
        }
        return new Line(TERMINAL.equals(kind) ? Kind.TERMINAL : Kind.EVENT, runId, seq, kind, event, raw);
    }

    private Line problem(long number, List<String> faults) {
        for (String fault : faults) {
            problems.add("line " + number + ": " + fault);
        }
        return Line.NONE;
    }

    /** 流已经断了契约：之后的行一律不存。 */
    public boolean broken() {
        return !problems.isEmpty();
    }

    /** 非空行数。 */
    public long lines() {
        return lines;
    }

    /** 进程退出后的结论。 */
    public Verdict verify(int exitCode) {
        List<String> all = new ArrayList<>(problems);
        if (!sawLine) {
            all.add("no events");
            return new Verdict(false, "interrupted", null, null, null, NO_TERMINAL, List.copyOf(all));
        }
        String status = terminalLines == 0 ? "" : terminal.path("payload").path("status").asText("");
        boolean isLast = terminalLines == 1 && TERMINAL.equals(lastKind);
        boolean isTerminalStatus = TERMINAL_STATUSES.contains(status);
        Integer expected = EXIT_CODES.get(status);
        boolean exitMismatch = terminalLines > 0 && (expected == null || expected != exitCode);
        if (terminalLines > 0 && !isLast) {
            all.add("a terminal state is not the last line");
        }
        if (terminalLines > 0 && !isTerminalStatus) {
            all.add("terminal status '" + status + "' is not terminal");
        }
        if (exitMismatch) {
            all.add("exit code " + exitCode + " does not match the terminal state " + status
                    + " (expected " + expected + ")");
        }
        // 有哪一行不合契约，整条流都不能信；流是完整的只是缺终态，才是“没有终态”。
        // 流完整、唯一的毛病是退出码对不上：才是退出码不符。
        String code;
        if (!problems.isEmpty()) {
            code = CONTRACT_BROKEN;
        } else if (terminalLines == 0) {
            code = NO_TERMINAL;
        } else if (!exitMismatch) {
            code = null;
        } else {
            code = isLast && isTerminalStatus ? EXIT_MISMATCH : CONTRACT_BROKEN;
        }
        JsonNode payload = terminalLines == 0 ? null : terminal.path("payload");
        return new Verdict(code == null, code == null ? status : "interrupted",
                payload == null ? null : payload.path("finish_reason").asText(null),
                payload == null ? null : payload.path("reason").asText(null), payload, code, List.copyOf(all));
    }

    private static String quote(String raw) {
        String text = raw.strip();
        return text.length() > 80 ? text.substring(0, 80) + "…" : text;
    }
}
