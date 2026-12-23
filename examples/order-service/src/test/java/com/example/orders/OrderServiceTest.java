package com.example.orders;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import org.junit.jupiter.api.Test;

class OrderServiceTest {

    @Test
    void listAllReturnsEveryOrder() {
        OrderService service = new OrderService(OrderService.defaultOrders());

        assertThat(service.listAll()).hasSize(12);
    }

    @Test
    void listAllKeepsInsertionOrder() {
        OrderService service = new OrderService(List.of(
                new Order("a", OrderStatus.NEW, null),
                new Order("b", OrderStatus.PAID, null)));

        assertThat(service.listAll()).extracting(Order::id).containsExactly("a", "b");
    }
}
