package com.aicoder.server.api;

import java.util.Map;

import org.springframework.http.HttpStatus;

/** 带着状态码和原因码的接口错误；{@code details} 是给调用方看的补充信息。 */
public class ApiException extends RuntimeException {

    private final HttpStatus status;
    private final String code;
    private final Map<String, Object> details;

    public ApiException(HttpStatus status, String code, String message) {
        this(status, code, message, null);
    }

    public ApiException(HttpStatus status, String code, String message, Map<String, Object> details) {
        super(message);
        this.status = status;
        this.code = code;
        this.details = details;
    }

    public static ApiException unknownTask(String taskId) {
        return new ApiException(HttpStatus.NOT_FOUND, "unknown_task", "没有这个任务：'" + taskId + "'。");
    }

    public HttpStatus getStatus() {
        return status;
    }

    public String getCode() {
        return code;
    }

    public Map<String, Object> getDetails() {
        return details;
    }
}
