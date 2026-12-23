package com.example.orders;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;

/** v2 接口：按状态分页。 */
class OrderServicePagingTest {

    private final OrderService service = new OrderService();

    @Test
    void filtersByStatusBeforePaging() {
        OrderPage page = service.listByStatus(OrderStatus.PAID, 0, 2);

        assertThat(page.items()).extracting(Order::id).containsExactly("o-001", "o-004");
        assertThat(page.total()).isEqualTo(5);
        assertThat(page.page()).isZero();
        assertThat(page.size()).isEqualTo(2);
    }

    @Test
    void lastPageMayBePartial() {
        OrderPage page = service.listByStatus(OrderStatus.PAID, 2, 2);

        assertThat(page.items()).extracting(Order::id).containsExactly("o-011");
        assertThat(page.total()).isEqualTo(5);
    }

    @Test
    void pagesBeyondTheEndAreEmpty() {
        assertThat(service.listByStatus(OrderStatus.PAID, 3, 2).items()).isEmpty();
        assertThat(service.listByStatus(OrderStatus.PAID, Integer.MAX_VALUE, 2).items()).isEmpty();
    }

    @Test
    void everyPageTogetherIsExactlyOneStatus() {
        for (OrderStatus status : OrderStatus.values()) {
            List<String> expected = OrderService.defaultOrders().stream()
                    .filter(order -> order.status() == status)
                    .map(Order::id)
                    .toList();
            List<String> walked = new ArrayList<>();
            for (int page = 0; page * 3 < expected.size(); page++) {
                walked.addAll(service.listByStatus(status, page, 3).items().stream()
                        .map(Order::id)
                        .toList());
            }
            assertThat(walked).as("all pages of %s", status).containsExactlyElementsOf(expected);
        }
    }

    @Test
    void statusWithoutOrdersHasAnEmptyFirstPage() {
        OrderPage page = service.listByStatus(OrderStatus.CANCELLED, 0, 2);

        assertThat(page.items()).isEmpty();
        assertThat(page.total()).isZero();
    }
}
