package com.aicoder.server.task;

import java.sql.Clob;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;

import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * 任务与事件的读写。所有状态变化都带版本号（{@code WHERE version = ?}）：两个写者
 * 同时改同一个任务时只有一个成功，另一个看到的是 0 行——迟到的事件就是这样被挡下的。
 */
@Repository
public class TaskRepository {

    /** 一次结束：终态、原因码、给人看的说明，以及进程的退出码和可信终态的结果。 */
    public record Outcome(TaskStatus status, String finishReason, String reason, Integer exitCode, String result,
                          String stderrTail) {
    }

    private static final String COLUMNS = "id, idempotency_key, request_hash, workspace, goal, status, finish_reason, "
            + "version, python_task_id, run_id, worker_pid, worker_started_at, exit_code, last_seq, last_event_kind, "
            + "late_events_dropped, last_late_event, reason, result, stderr_tail, created_at, started_at, finished_at";

    private static final RowMapper<Task> TASK = (rs, row) -> {
        Task task = new Task();
        task.setId(rs.getString("id"));
        task.setIdempotencyKey(rs.getString("idempotency_key"));
        task.setRequestHash(rs.getString("request_hash"));
        task.setWorkspace(rs.getString("workspace"));
        task.setGoal(rs.getString("goal"));
        task.setStatus(TaskStatus.valueOf(rs.getString("status")));
        task.setFinishReason(rs.getString("finish_reason"));
        task.setVersion(rs.getLong("version"));
        task.setPythonTaskId(rs.getString("python_task_id"));
        task.setRunId(rs.getString("run_id"));
        long pid = rs.getLong("worker_pid");
        if (!rs.wasNull()) {
            task.setWorkerPid(pid);
        }
        task.setWorkerStartedAt(instant(rs, "worker_started_at"));
        int exit = rs.getInt("exit_code");
        if (!rs.wasNull()) {
            task.setExitCode(exit);
        }
        task.setLastSeq(rs.getLong("last_seq"));
        task.setLastEventKind(rs.getString("last_event_kind"));
        task.setLateEventsDropped(rs.getLong("late_events_dropped"));
        task.setLastLateEvent(rs.getString("last_late_event"));
        task.setReason(rs.getString("reason"));
        task.setResult(clob(rs, "result"));
        task.setStderrTail(clob(rs, "stderr_tail"));
        task.setCreatedAt(instant(rs, "created_at"));
        task.setStartedAt(instant(rs, "started_at"));
        task.setFinishedAt(instant(rs, "finished_at"));
        return task;
    };

    private static final RowMapper<TaskEvent> EVENT = (rs, row) -> new TaskEvent(
            rs.getString("run_id"), rs.getLong("seq"), rs.getString("task_id"), rs.getString("kind"),
            clob(rs, "line"), instant(rs, "received_at"));

    private final JdbcTemplate jdbc;
    private final TransactionTemplate tx;

    public TaskRepository(JdbcTemplate jdbc, TransactionTemplate tx) {
        this.jdbc = jdbc;
        this.tx = tx;
    }

    /** 新建一个排队中的任务。幂等键或工作区已被占用时抛 {@link DuplicateKeyException}。 */
    public void insert(Task task) {
        jdbc.update("INSERT INTO tasks (id, idempotency_key, request_hash, workspace, goal, status, version, "
                            + "workspace_slot, created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
                task.getId(), task.getIdempotencyKey(), task.getRequestHash(), task.getWorkspace(), task.getGoal(),
                task.getStatus().name(), task.getWorkspace(), Timestamp.from(task.getCreatedAt()));
    }

    public Optional<Task> find(String id) {
        return jdbc.query("SELECT " + COLUMNS + " FROM tasks WHERE id = ?", TASK, id).stream().findFirst();
    }

    public Optional<Task> findByIdempotencyKey(String key) {
        return jdbc.query("SELECT " + COLUMNS + " FROM tasks WHERE idempotency_key = ?", TASK, key).stream().findFirst();
    }

    /** 排队、运行、正在取消的任务。 */
    public List<Task> findActive() {
        return jdbc.query("SELECT " + COLUMNS + " FROM tasks WHERE status IN ('QUEUED', 'RUNNING', 'CANCELLING') "
                + "ORDER BY created_at", TASK);
    }

    /**
     * 一次状态迁移：只有任务仍在 {@code from}、版本也还是 {@code expectedVersion} 时才改。
     * 终态的任务永远匹配不到——它的行不会再被任何迁移改写。到达终态的同时放开工作区。
     */
    public boolean move(String id, TaskStatus from, TaskStatus to, long expectedVersion, String finishReason,
                        String reason) {
        int rows = jdbc.update("UPDATE tasks SET status = ?, finish_reason = ?, reason = ?, version = version + 1, "
                                       + "started_at = CASE WHEN ? = 'RUNNING' THEN ? ELSE started_at END, "
                                       + "finished_at = CASE WHEN ? = 1 THEN ? ELSE finished_at END, "
                                       + "workspace_slot = CASE WHEN ? = 1 THEN NULL ELSE workspace_slot END "
                                       + "WHERE id = ? AND status = ? AND version = ? AND status IN ('QUEUED', 'RUNNING', 'CANCELLING')",
                to.name(), finishReason, reason, to.name(), now(), to.isTerminal() ? 1 : 0, now(),
                to.isTerminal() ? 1 : 0, id, from.name(), expectedVersion);
        return rows == 1;
    }

    /**
     * 结束一个任务，和它的终态事件（如果有）在同一个事务里写入。任务已经不在 {@code from}
     * 或版本已变，就什么都不写——终态不会被覆盖。
     */
    public boolean finish(String id, TaskStatus from, Outcome outcome, long expectedVersion, TaskEvent terminal) {
        Boolean done = tx.execute(status -> {
            int rows = jdbc.update("UPDATE tasks SET status = ?, finish_reason = ?, reason = ?, exit_code = ?, result = ?, "
                                           + "stderr_tail = ?, version = version + 1, finished_at = ?, workspace_slot = NULL, "
                                           + "last_seq = GREATEST(last_seq, ?), last_event_kind = COALESCE(?, last_event_kind) "
                                           + "WHERE id = ? AND status = ? AND version = ? "
                                           + "AND status IN ('QUEUED', 'RUNNING', 'CANCELLING')",
                    outcome.status().name(), outcome.finishReason(), outcome.reason(), outcome.exitCode(),
                    outcome.result(), outcome.stderrTail(), now(),
                    terminal == null ? 0L : terminal.seq(), terminal == null ? null : terminal.kind(),
                    id, from.name(), expectedVersion);
            if (rows != 1) {
                status.setRollbackOnly();
                return false;
            }
            if (terminal != null) {
                insertEvent(terminal);
            }
            return true;
        });
        return Boolean.TRUE.equals(done);
    }

    /**
     * 存一条运行事件，同一个事务里推进任务的最后序号。任务已不在运行（被取消之外的方式结束）
     * 时什么都不写并返回 false；序号重复抛 {@link DuplicateKeyException}（唯一约束）。
     */
    public boolean appendEvent(TaskEvent event) {
        Boolean stored = tx.execute(status -> {
            int rows = jdbc.update("UPDATE tasks SET last_seq = ?, last_event_kind = ? "
                                           + "WHERE id = ? AND status IN ('RUNNING', 'CANCELLING')",
                    event.seq(), event.kind(), event.taskId());
            if (rows != 1) {
                status.setRollbackOnly();
                return false;
            }
            insertEvent(event);
            return true;
        });
        return Boolean.TRUE.equals(stored);
    }

    private void insertEvent(TaskEvent event) {
        jdbc.update("INSERT INTO task_events (run_id, seq, task_id, kind, line, received_at) VALUES (?, ?, ?, ?, ?, ?)",
                event.runId(), event.seq(), event.taskId(), event.kind(), event.line(),
                OffsetDateTime.ofInstant(event.receivedAt(), ZoneOffset.UTC));
    }

    /** 记一次迟到的事件：只计数、留下最后一条的说明，不写事件行，也不动状态和版本。 */
    public void noteLate(String id, String description) {
        jdbc.update("UPDATE tasks SET late_events_dropped = late_events_dropped + 1, last_late_event = ? WHERE id = ?",
                abbreviate(description, 200), id);
    }

    public void setWorker(String id, Long pid, Instant startedAt) {
        jdbc.update("UPDATE tasks SET worker_pid = ?, worker_started_at = ? WHERE id = ?", pid,
                startedAt == null ? null : OffsetDateTime.ofInstant(startedAt, ZoneOffset.UTC), id);
    }

    public void setRun(String id, String pythonTaskId, String runId) {
        jdbc.update("UPDATE tasks SET python_task_id = ?, run_id = ? WHERE id = ?", pythonTaskId, runId, id);
    }

    /** 序号大于 {@code afterSeq} 的事件，按序号排列。 */
    public List<TaskEvent> eventsAfter(String taskId, long afterSeq) {
        return jdbc.query("SELECT run_id, seq, task_id, kind, line, received_at FROM task_events "
                + "WHERE task_id = ? AND seq > ? ORDER BY seq", EVENT, taskId, afterSeq);
    }

    public long countEvents(String taskId) {
        Long count = jdbc.queryForObject("SELECT COUNT(*) FROM task_events WHERE task_id = ?", Long.class, taskId);
        return count == null ? 0 : count;
    }

    private static OffsetDateTime now() {
        return OffsetDateTime.now(ZoneOffset.UTC);
    }

    private static Instant instant(ResultSet rs, String column) throws SQLException {
        OffsetDateTime time = rs.getObject(column, OffsetDateTime.class);
        return time == null ? null : time.toInstant();
    }

    private static String clob(ResultSet rs, String column) throws SQLException {
        Clob clob = rs.getClob(column);
        if (clob == null) {
            return rs.getString(column);
        }
        try {
            return clob.getSubString(1, (int) clob.length());
        } finally {
            clob.free();
        }
    }

    static String abbreviate(String text, int max) {
        if (text == null) {
            return null;
        }
        return text.length() <= max ? text : text.substring(0, max - 1) + "…";
    }
}
