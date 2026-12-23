package com.aicoder.server.worker;

import java.io.IOException;
import java.nio.file.Path;

import com.aicoder.server.task.Task;
import com.aicoder.server.workspace.Workspace;

/** 替一个任务启动 Worker。真实实现起一个 Python 子进程；测试里换成假的。 */
public interface WorkerLauncher {

    /**
     * 启动 Worker。{@code stopFile} 是请求正常停止的信号：它一旦出现，Worker 应当在下一个
     * 安全点以 {@code cancelled} 结束。启动前它必须不存在。
     */
    WorkerHandle launch(Workspace workspace, Task task, Path stopFile) throws IOException;
}
