package com.aicoder.server.task;

import java.time.Instant;

/** {@code tasks} 表的一行。 */
public final class Task {
    private String id;
    private String idempotencyKey;
    private String requestHash;
    private String workspace;
    private String goal;
    private TaskStatus status;
    private String finishReason;
    private long version;
    private String pythonTaskId;
    private String runId;
    private Long workerPid;
    private Instant workerStartedAt;
    private Integer exitCode;
    private long lastSeq;
    private String lastEventKind;
    private long lateEventsDropped;
    private String lastLateEvent;
    private String reason;
    private String result;
    private String stderrTail;
    private Instant createdAt;
    private Instant startedAt;
    private Instant finishedAt;

    public String getId() { return id; }
    public void setId(String id) { this.id = id; }
    public String getIdempotencyKey() { return idempotencyKey; }
    public void setIdempotencyKey(String idempotencyKey) { this.idempotencyKey = idempotencyKey; }
    public String getRequestHash() { return requestHash; }
    public void setRequestHash(String requestHash) { this.requestHash = requestHash; }
    public String getWorkspace() { return workspace; }
    public void setWorkspace(String workspace) { this.workspace = workspace; }
    public String getGoal() { return goal; }
    public void setGoal(String goal) { this.goal = goal; }
    public TaskStatus getStatus() { return status; }
    public void setStatus(TaskStatus status) { this.status = status; }
    public String getFinishReason() { return finishReason; }
    public void setFinishReason(String finishReason) { this.finishReason = finishReason; }
    public long getVersion() { return version; }
    public void setVersion(long version) { this.version = version; }
    public String getPythonTaskId() { return pythonTaskId; }
    public void setPythonTaskId(String pythonTaskId) { this.pythonTaskId = pythonTaskId; }
    public String getRunId() { return runId; }
    public void setRunId(String runId) { this.runId = runId; }
    public Long getWorkerPid() { return workerPid; }
    public void setWorkerPid(Long workerPid) { this.workerPid = workerPid; }
    public Instant getWorkerStartedAt() { return workerStartedAt; }
    public void setWorkerStartedAt(Instant workerStartedAt) { this.workerStartedAt = workerStartedAt; }
    public Integer getExitCode() { return exitCode; }
    public void setExitCode(Integer exitCode) { this.exitCode = exitCode; }
    public long getLastSeq() { return lastSeq; }
    public void setLastSeq(long lastSeq) { this.lastSeq = lastSeq; }
    public String getLastEventKind() { return lastEventKind; }
    public void setLastEventKind(String lastEventKind) { this.lastEventKind = lastEventKind; }
    public long getLateEventsDropped() { return lateEventsDropped; }
    public void setLateEventsDropped(long lateEventsDropped) { this.lateEventsDropped = lateEventsDropped; }
    public String getLastLateEvent() { return lastLateEvent; }
    public void setLastLateEvent(String lastLateEvent) { this.lastLateEvent = lastLateEvent; }
    public String getReason() { return reason; }
    public void setReason(String reason) { this.reason = reason; }
    public String getResult() { return result; }
    public void setResult(String result) { this.result = result; }
    public String getStderrTail() { return stderrTail; }
    public void setStderrTail(String stderrTail) { this.stderrTail = stderrTail; }
    public Instant getCreatedAt() { return createdAt; }
    public void setCreatedAt(Instant createdAt) { this.createdAt = createdAt; }
    public Instant getStartedAt() { return startedAt; }
    public void setStartedAt(Instant startedAt) { this.startedAt = startedAt; }
    public Instant getFinishedAt() { return finishedAt; }
    public void setFinishedAt(Instant finishedAt) { this.finishedAt = finishedAt; }
}
