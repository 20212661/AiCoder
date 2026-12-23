package com.aicoder.server.api;

import java.time.Instant;
import java.util.Map;

import com.aicoder.server.task.Task;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * 任务在接口上的样子。状态是小写的，与 Python 一致；{@code result} 只在采信了 Python 的
 * 有效终态时才有，是那个 {@code RunResult}。
 */
public record TaskView(
        String id,
        String idempotencyKey,
        String workspace,
        String goal,
        String status,
        boolean terminal,
        String finishReason,
        long version,
        String pythonTaskId,
        String runId,
        Long workerPid,
        Instant workerStartedAt,
        Integer exitCode,
        long eventCount,
        long lastSeq,
        String lastEventKind,
        long lateEventsDropped,
        String lastLateEvent,
        String reason,
        JsonNode result,
        String stderrTail,
        Instant createdAt,
        Instant startedAt,
        Instant finishedAt,
        Map<String, String> links) {

    public static TaskView of(Task task, long eventCount, ObjectMapper json) {
        JsonNode result = null;
        if (task.getResult() != null && !task.getResult().isBlank()) {
            try {
                result = json.readTree(task.getResult());
            } catch (JsonProcessingException error) {
                throw new IllegalStateException("task " + task.getId() + " has an unreadable result", error);
            }
        }
        return new TaskView(task.getId(), task.getIdempotencyKey(), task.getWorkspace(), task.getGoal(),
                task.getStatus().apiName(), task.getStatus().isTerminal(), task.getFinishReason(), task.getVersion(),
                task.getPythonTaskId(), task.getRunId(), task.getWorkerPid(), task.getWorkerStartedAt(),
                task.getExitCode(), eventCount, task.getLastSeq(), task.getLastEventKind(),
                task.getLateEventsDropped(), task.getLastLateEvent(), task.getReason(), result,
                task.getStderrTail(), task.getCreatedAt(), task.getStartedAt(), task.getFinishedAt(),
                Map.of("self", "/tasks/" + task.getId(), "events", "/tasks/" + task.getId() + "/events",
                        "cancel", "/tasks/" + task.getId() + "/cancel"));
    }
}
