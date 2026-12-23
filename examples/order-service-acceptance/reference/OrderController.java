package com.example.orders;

import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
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

    /**
     * v2 接口：GET /api/orders?status=PAID&page=0&size=2 返回一页订单。
     * 只有带 status 参数的请求才会到这里，所以 v1 的响应不变。
     */
    @GetMapping(params = "status")
    public OrderPage listByStatus(@RequestParam OrderStatus status,
                                  @RequestParam(defaultValue = "0") int page,
                                  @RequestParam(defaultValue = "20") int size) {
        return orderService.listByStatus(status, page, size);
    }
}
