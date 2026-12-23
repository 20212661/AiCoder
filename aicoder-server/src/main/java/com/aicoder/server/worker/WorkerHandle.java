package com.aicoder.server.worker;

import java.io.IOException;
import java.io.InputStream;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Optional;

/** 一个正在运行的 Worker：它的管道、怎么等它结束、怎么请它停。 */
public interface WorkerHandle {

    /** 进程号；没有真实进程时是 -1。 */
    long pid();

    /** 进程的启动时刻；用来在服务重启后认出“这是我们启动的那个进程”。 */
    Optional<Instant> startedAt();

    /** 事件流：每行一个 JSON。 */
    InputStream stdout();

    /** 日志。 */
    InputStream stderr();

    /** 等到 Worker 结束，返回退出码。 */
    int waitFor() throws InterruptedException;

    /** 最多等 {@code timeout}；Worker 已经结束返回 true。 */
    boolean awaitExit(Duration timeout) throws InterruptedException;

    /** 请求正常停止：不是强杀，由 Worker 在下一个安全点自行结束。 */
    void requestStop() throws IOException;

    /** 立刻结束 Worker 和它派生的全部进程。 */
    void kill();

    /**
     * 此刻由这个 Worker 派生的进程。Windows 上虚拟环境的 {@code python.exe} 只是个启动器，
     * 真正的解释器是它的子进程——所以只结束 Worker 本身，可能留下一个还在干活的孤儿。
     * 没有真实进程时为空。
     */
    default List<ChildProcess> descendants() {
        return List.of();
    }

    /** 一个由 Worker 派生的进程：进程号，和它启动的时刻（用来认出被复用的进程号）。 */
    record ChildProcess(long pid, Instant startedAt) {
    }
}
