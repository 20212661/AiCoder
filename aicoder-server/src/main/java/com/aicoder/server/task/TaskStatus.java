package com.aicoder.server.task;

import java.util.Locale;
import java.util.Optional;

/**
 * 任务在服务里的状态。
 *
 * <p>前三个未结束；其余都是终态，只会到达一次。中间五个是 Python 的有效终态，名字与
 * {@code run_finished.payload.status} 相同——只有整条流和退出码都核对过的终态才会写进来。
 * 最后两个是服务自己的终态：取消（请求被接受）和中断（没有可信终态）。
 */
public enum TaskStatus {
    QUEUED, RUNNING, CANCELLING,
    SUCCEEDED, FAILED, BLOCKED, UNVERIFIED, BUDGET_EXHAUSTED, CANCELLED,
    INTERRUPTED;

    /** 对外的写法，与 Python 一致：小写。 */
    public String apiName() {
        return name().toLowerCase(Locale.ROOT);
    }

    /** 终态：不会再变。 */
    public boolean isTerminal() {
        return ordinal() >= SUCCEEDED.ordinal();
    }

    /** 未结束：排队、运行或正在取消。 */
    public boolean isActive() {
        return !isTerminal();
    }

    /** Python 的终态名；不是终态名时为空。 */
    public static Optional<TaskStatus> fromApiName(String name) {
        for (TaskStatus status : values()) {
            if (status != QUEUED && status != RUNNING && status != CANCELLING && status != INTERRUPTED
                    && status.apiName().equals(name)) {
                return Optional.of(status);
            }
        }
        return Optional.empty();
    }
}
