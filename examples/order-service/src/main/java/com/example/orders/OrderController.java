package com.example.orders;

import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/orders")
public class OrderController {

    private final OrderService orderService;

    public OrderController(OrderService orderService) {
        this.orderService = orderService;
    }

    /**
     * v1 接口：GET /api/orders 返回全部订单的 JSON 数组。
     * 已有调用方依赖这个响应格式，新增功能时不要改变它。
     */
    @GetMapping
    public List<Order> listAll() {
        return orderService.listAll();
    }
}
