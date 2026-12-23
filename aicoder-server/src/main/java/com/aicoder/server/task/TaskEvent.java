package com.aicoder.server.task;

import java.time.Instant;

/** {@code task_events} 表的一行：Worker 标准输出的一行，原样保存。 */
public record TaskEvent(String runId, long seq, String taskId, String kind, String line, Instant receivedAt) {
}
