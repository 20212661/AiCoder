package com.example.orders;

import java.math.BigDecimal;
import java.util.List;

/**
 * 订单查询服务。演示用，数据放在内存里。
 */
public class OrderService {

    private final List<Order> orders;

    public OrderService() {
        this(defaultOrders());
    }

    public OrderService(List<Order> orders) {
        this.orders = List.copyOf(orders);
    }

    /**
     * v1 接口：返回全部订单，保持插入顺序。
     * 移动端和报表服务都在调用，不要改签名和返回内容。
     */
    public List<Order> listAll() {
        return orders;
    }

    /** 演示数据：5 条 PAID、4 条 NEW、3 条 SHIPPED，没有 CANCELLED。 */
    static List<Order> defaultOrders() {
        return List.of(
                new Order("o-001", OrderStatus.PAID, new BigDecimal("19.90")),
                new Order("o-002", OrderStatus.NEW, new BigDecimal("120.00")),
                new Order("o-003", OrderStatus.SHIPPED, new BigDecimal("8.50")),
                new Order("o-004", OrderStatus.PAID, new BigDecimal("260.00")),
                new Order("o-005", OrderStatus.NEW, new BigDecimal("42.00")),
                new Order("o-006", OrderStatus.PAID, new BigDecimal("75.20")),
                new Order("o-007", OrderStatus.SHIPPED, new BigDecimal("15.00")),
                new Order("o-008", OrderStatus.NEW, new BigDecimal("640.00")),
                new Order("o-009", OrderStatus.PAID, new BigDecimal("33.33")),
                new Order("o-010", OrderStatus.NEW, new BigDecimal("9.99")),
                new Order("o-011", OrderStatus.PAID, new BigDecimal("480.00")),
                new Order("o-012", OrderStatus.SHIPPED, new BigDecimal("58.80"))
        );
    }
}
