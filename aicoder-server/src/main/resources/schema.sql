-- AiCoder 任务服务的全部表（W7 / H19）。
-- 每次启动都执行，所以只写 CREATE TABLE IF NOT EXISTS。

-- 任务：一行一个任务。状态带版本号，每次状态变化版本加一；
-- 终态之后任何更新都匹配不到行（WHERE version = ?），所以终态不会被覆盖。
CREATE TABLE IF NOT EXISTS tasks (
    id                  VARCHAR(32)    NOT NULL PRIMARY KEY,
    -- 请求幂等键：同一个键只能建一个任务（W7-1）。
    idempotency_key     VARCHAR(128)   NOT NULL,
    -- 请求内容的摘要：同键不同内容返回冲突，而不是当成重放。
    request_hash        CHAR(64)       NOT NULL,
    workspace           VARCHAR(64)    NOT NULL,
    goal                VARCHAR(4000)  NOT NULL,
    status              VARCHAR(20)    NOT NULL,
    finish_reason       VARCHAR(64),
    version             BIGINT         NOT NULL,
    python_task_id      VARCHAR(64),
    run_id              VARCHAR(64),
    worker_pid          BIGINT,
    worker_started_at   TIMESTAMP(6) WITH TIME ZONE,
    exit_code           INTEGER,
    last_seq            BIGINT         NOT NULL DEFAULT 0,
    last_event_kind     VARCHAR(64),
    late_events_dropped BIGINT         NOT NULL DEFAULT 0,
    last_late_event     VARCHAR(200),
    reason              VARCHAR(2000),
    result              CLOB,
    stderr_tail         CLOB,
    -- 未结束的任务占着工作区：同一个工作区同时只能有一个（唯一约束保证，NULL 之间不冲突）。
    workspace_slot      VARCHAR(64),
    created_at          TIMESTAMP(6) WITH TIME ZONE NOT NULL,
    started_at          TIMESTAMP(6) WITH TIME ZONE,
    finished_at         TIMESTAMP(6) WITH TIME ZONE,
    CONSTRAINT uq_tasks_idempotency_key UNIQUE (idempotency_key),
    CONSTRAINT uq_tasks_workspace_slot UNIQUE (workspace_slot)
);

-- 运行事件：Worker 标准输出的每一行，原样保存。
-- 一个运行里序号唯一（W7-3：续传不重复、无缺口）。
CREATE TABLE IF NOT EXISTS task_events (
    run_id       VARCHAR(64)  NOT NULL,
    seq          BIGINT       NOT NULL,
    task_id      VARCHAR(32)  NOT NULL,
    kind         VARCHAR(64)  NOT NULL,
    line         CLOB         NOT NULL,
    received_at  TIMESTAMP(6) WITH TIME ZONE NOT NULL,
    CONSTRAINT pk_task_events PRIMARY KEY (run_id, seq),
    CONSTRAINT fk_task_events_task FOREIGN KEY (task_id) REFERENCES tasks(id)
);
