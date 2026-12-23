package com.aicoder.server.api;

import java.util.Map;

/** 出错时的响应体：{@code error} 是原因码，{@code message} 是给人看的说明。 */
public record ApiError(String error, String message, Map<String, Object> details) {
}
