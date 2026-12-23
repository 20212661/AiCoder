package com.aicoder.server.worker;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** 进程树的操作。先结束子孙，再结束自己：反过来做，子孙会在父进程消失后成为孤儿。 */
public final class Processes {

    private Processes() {
    }

    /** 立刻结束 {@code root} 和它此刻的子孙。 */
    public static void killTree(ProcessHandle root) {
        for (int round = 0; round < 5; round++) {
            List<ProcessHandle> descendants = root.descendants().toList();
            if (descendants.isEmpty()) {
                break;
            }
            descendants.forEach(ProcessHandle::destroyForcibly);
        }
        root.destroyForcibly();
    }

    /**
     * {@code pid} 现在是不是我们当初启动的那个进程？进程号会被复用，所以启动时刻也要对得上；
     * 对不上或者拿不到启动时刻时一律当作不是——宁可留下一个孤儿，也不结束别人的进程。
     */
    public static boolean isSameProcess(long pid, Instant startedAt) {
        if (startedAt == null) {
            return false;
        }
        Optional<ProcessHandle> handle = ProcessHandle.of(pid);
        return handle.isPresent() && isSameProcess(handle.get(), startedAt);
    }

    /** 同上，对已经拿到的句柄判断：拿一次句柄、判断和结束都用它，中间不再查第二次。 */
    public static boolean isSameProcess(ProcessHandle handle, Instant startedAt) {
        if (startedAt == null || !handle.isAlive()) {
            return false;
        }
        Optional<Instant> actual = handle.info().startInstant();
        return actual.isPresent() && Duration.between(startedAt, actual.get()).abs().compareTo(Duration.ofSeconds(1)) < 0;
    }

    /**
     * Worker 运行期间见过的子孙进程里，现在还活着的是孤儿——结束它们，返回结束的个数。
     * Worker 自己已经不在了，没法再问它“你的孩子是谁”，所以只能靠运行期间记下的这份名单；
     * 进程号被别人复用了的不算（{@link #isSameProcess}）。
     *
     * <p>句柄只查一次。查两次的话，进程可能在两次查询之间自己退出——启动器被结束之后，
     * 它的解释器会跟着结束——第二次查询就什么都没有，本该记成 {@code no_terminal_state} 的任务
     * 被记成了 {@code service_error}（2026-12-23 实测到一次）。已经走了的进程不算结束，也不报错。
     */
    public static int killSurvivors(Map<Long, Instant> remembered) {
        int ended = 0;
        for (Map.Entry<Long, Instant> rememberedProcess : remembered.entrySet()) {
            Optional<ProcessHandle> handle = ProcessHandle.of(rememberedProcess.getKey());
            if (handle.isPresent() && isSameProcess(handle.get(), rememberedProcess.getValue())) {
                LoggerFactory.getLogger(Processes.class).info("ending an orphaned process {} started at {}",
                        rememberedProcess.getKey(), rememberedProcess.getValue());
                killTree(handle.get());
                ended++;
            }
        }
        return ended;
    }
}
