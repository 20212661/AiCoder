package com.aicoder.server.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** {@code aicoder.server.*}：服务自己的设置，都不是请求能改的。 */
@ConfigurationProperties("aicoder.server")
public class ServerProperties {

    /** 登记列表文件（JSON）：名称 -> 本地样例目录。 */
    private String registry = "./workspaces.json";
    /** Python 解释器。留空时按约定去找（见 PythonWorkerLauncher）。 */
    private String python = "";
    /** aicoder 包所在的目录。留空时取当前目录或其上一级中含 aicoder/__init__.py 的那个。 */
    private String packageRoot = "";
    /** 运行数据目录：停止文件等。数据库默认也在这里。 */
    private String dataDir = "./data";
    /** 同时运行的 Python 进程数。 */
    private int concurrency = 2;
    /** 排队等候的任务上限。 */
    private int queueCapacity = 8;
    /** 取消时，写完停止文件后等这么久；还没停就清理进程树。 */
    private long cancelGraceSeconds = 10;
    /** 清理进程树后等这么久。 */
    private long killTimeoutSeconds = 10;
    /** 进程退出后给标准输出留的排空时间（Worker 的子进程可能还握着管道）。 */
    private long drainTimeoutSeconds = 3;
    /** 每个任务同时最多的 SSE 订阅数。 */
    private int maxSubscribersPerTask = 8;

    public String getRegistry() { return registry; }
    public void setRegistry(String registry) { this.registry = registry; }
    public String getPython() { return python; }
    public void setPython(String python) { this.python = python; }
    public String getPackageRoot() { return packageRoot; }
    public void setPackageRoot(String packageRoot) { this.packageRoot = packageRoot; }
    public String getDataDir() { return dataDir; }
    public void setDataDir(String dataDir) { this.dataDir = dataDir; }
    public int getConcurrency() { return concurrency; }
    public void setConcurrency(int concurrency) { this.concurrency = concurrency; }
    public int getQueueCapacity() { return queueCapacity; }
    public void setQueueCapacity(int queueCapacity) { this.queueCapacity = queueCapacity; }
    public long getCancelGraceSeconds() { return cancelGraceSeconds; }
    public void setCancelGraceSeconds(long cancelGraceSeconds) { this.cancelGraceSeconds = cancelGraceSeconds; }
    public long getKillTimeoutSeconds() { return killTimeoutSeconds; }
    public void setKillTimeoutSeconds(long killTimeoutSeconds) { this.killTimeoutSeconds = killTimeoutSeconds; }
    public long getDrainTimeoutSeconds() { return drainTimeoutSeconds; }
    public void setDrainTimeoutSeconds(long drainTimeoutSeconds) { this.drainTimeoutSeconds = drainTimeoutSeconds; }
    public int getMaxSubscribersPerTask() { return maxSubscribersPerTask; }
    public void setMaxSubscribersPerTask(int maxSubscribersPerTask) { this.maxSubscribersPerTask = maxSubscribersPerTask; }
}
