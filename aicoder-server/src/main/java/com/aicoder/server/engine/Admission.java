package com.aicoder.server.engine;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Semaphore;

import com.aicoder.server.config.ServerProperties;
import org.springframework.stereotype.Component;

/**
 * 准入：最多同时有“并发数 + 排队上限”个任务被接受。占满了就明确拒绝，不排一条看不见的长队。
 * 一个任务从被接受到到达终态占着一个名额（排队时被取消的立刻归还）。
 */
@Component
public class Admission {

    private final Semaphore permits;
    private final Set<String> admitted = ConcurrentHashMap.newKeySet();
    private final int capacity;

    public Admission(ServerProperties properties) {
        this.capacity = Math.max(1, properties.getConcurrency()) + Math.max(0, properties.getQueueCapacity());
        this.permits = new Semaphore(capacity);
    }

    /** 还有名额就占一个；返回 false 表示队列已满。 */
    public boolean admit(String taskId) {
        if (!permits.tryAcquire()) {
            return false;
        }
        admitted.add(taskId);
        return true;
    }

    /** 归还名额；同一个任务只归还一次。 */
    public void release(String taskId) {
        if (admitted.remove(taskId)) {
            permits.release();
        }
    }

    public int capacity() {
        return capacity;
    }

    public int available() {
        return permits.availablePermits();
    }
}
