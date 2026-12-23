package com.example.orders;

import java.math.BigDecimal;

/**
 * 一条订单。{@code id} 全局唯一，所有列表接口都按插入顺序返回。
 */
public record Order(String id, OrderStatus status, BigDecimal amount) {
}
