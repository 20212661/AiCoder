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

    /**
     * v2 接口：按状态分页。先筛选再分页，所以 {@code total} 是该状态的总数，
     * 除最后一页外每页都是满的，按顺序翻完所有页恰好得到全部匹配订单。
     */
    public OrderPage listByStatus(OrderStatus status, int page, int size) {
        if (status == null) {
            throw new IllegalArgumentException("status is required");
        }
        if (page < 0) {
            throw new IllegalArgumentException("page must be >= 0");
        }
        if (size < 1) {
            throw new IllegalArgumentException("size must be >= 1");
        }
        List<Order> matched = orders.stream()
                .filter(order -> order.status() == status)
                .toList();
        // 越过末尾的页返回空页而不是抛异常；用 long 相乘，页号很大也不会溢出。
        int from = (int) Math.min((long) page * size, matched.size());
        // 最后一页可以不满。
        int to = Math.min(from + size, matched.size());
        return new OrderPage(matched.subList(from, to), page, size, matched.size());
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
