package com.aicoder.server.api;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/**
 * 提交一个任务。请求里只有三样：登记的工作区名称、需求文本、幂等键。
 * 没有路径，没有命令，没有权限和预算——那些属于登记列表，不属于请求。
 *
 * @param workspace      登记的工作区名称
 * @param goal           需求文本，就是 {@code aicoder exec} 的那一个参数
 * @param idempotencyKey 幂等键；也可以用请求头 {@code Idempotency-Key}
 */
public record CreateTaskRequest(
        @NotBlank(message = "workspace is required")
        @Size(max = 64, message = "workspace is a name, not a path")
        String workspace,
        @NotBlank(message = "goal is required")
        @Size(max = 4000, message = "goal is at most 4000 characters")
        String goal,
        @Size(max = 128, message = "idempotencyKey is at most 128 characters")
        String idempotencyKey) {
}
