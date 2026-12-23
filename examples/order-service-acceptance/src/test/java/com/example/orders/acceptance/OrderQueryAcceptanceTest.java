package com.example.orders.acceptance;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;
import static org.springframework.test.web.servlet.setup.MockMvcBuilders.standaloneSetup;

import com.example.orders.Order;
import com.example.orders.OrderController;
import com.example.orders.OrderService;
import com.example.orders.OrderStatus;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * 订单查询需求的外部验收用例。它们只经过 HTTP 接口，不依赖任何实现细节，
 * 所以原始版本、参考解和模型的补丁都能用同一份代码判定。
 *
 * 一个测试对应一条需求，judge.py 按方法名汇总结果。
 */
class OrderQueryAcceptanceTest {

    /** 固定数据：PAID 5 条、NEW 3 条、SHIPPED 2 条、CANCELLED 0 条。 */
    private static final List<Order> SEED = List.of(
            order("o-01", OrderStatus.NEW),
            order("o-02", OrderStatus.PAID),
            order("o-03", OrderStatus.NEW),
            order("o-04", OrderStatus.SHIPPED),
            order("o-05", OrderStatus.PAID),
            order("o-06", OrderStatus.PAID),
            order("o-07", OrderStatus.NEW),
            order("o-08", OrderStatus.SHIPPED),
            order("o-09", OrderStatus.PAID),
            order("o-10", OrderStatus.PAID));

    private static final ObjectMapper JSON = new ObjectMapper();

    private final MockMvc api = standaloneSetup(new OrderController(new OrderService(SEED))).build();

    @Test
    void statusFilterKeepsOnlyMatchingOrdersInOrder() throws Exception {
        JsonNode body = getJson("status", "PAID", "page", "0", "size", "2");

        assertThat(ids(body)).containsExactly("o-02", "o-05");
        assertThat(body.get("total").asInt()).isEqualTo(5);
        assertThat(body.get("page").asInt()).isZero();
        assertThat(body.get("size").asInt()).isEqualTo(2);
    }

    @Test
    void lastPageIsPartialAndPagesBeyondTheEndAreEmpty() throws Exception {
        assertThat(ids(getJson("status", "PAID", "page", "2", "size", "2"))).containsExactly("o-10");

        JsonNode beyond = getJson("status", "PAID", "page", "7", "size", "2");
        assertThat(ids(beyond)).isEmpty();
        assertThat(beyond.get("total").asInt()).isEqualTo(5);
    }

    @Test
    void pagesInSequenceNeitherRepeatNorSkip() throws Exception {
        for (OrderStatus status : List.of(OrderStatus.PAID, OrderStatus.NEW, OrderStatus.SHIPPED)) {
            List<String> expected = SEED.stream()
                    .filter(order -> order.status() == status).map(Order::id).toList();
            List<String> walked = new ArrayList<>();
            int total = Integer.MAX_VALUE;
            // 只有最后一页可以不满；每页都满时继续翻，直到越过总页数。
            for (int page = 0; page * 3 < total; page++) {
                JsonNode body = getJson("status", status.name(), "page", String.valueOf(page), "size", "3");
                total = body.get("total").asInt();
                List<String> items = ids(body);
                if (page * 3 + items.size() < total) {
                    assertThat(items).as("page %d of %s must be full", page, status).hasSize(3);
                }
                walked.addAll(items);
            }
            assertThat(walked).as("every page of %s, in order", status)
                    .containsExactlyElementsOf(expected);
        }
    }

    @Test
    void statusWithNoOrdersGivesAnEmptyPage() throws Exception {
        JsonNode body = getJson("status", "CANCELLED", "page", "0", "size", "2");

        assertThat(ids(body)).isEmpty();
        assertThat(body.get("total").asInt()).isZero();
    }

    @Test
    void oldApiStillReturnsTheFullArray() throws Exception {
        MvcResult result = api.perform(get("/api/orders")).andExpect(status().isOk()).andReturn();
        JsonNode body = JSON.readTree(result.getResponse().getContentAsString(StandardCharsets.UTF_8));

        assertThat(body.isArray()).as("GET /api/orders without parameters").isTrue();
        assertThat(ids(body)).containsExactlyElementsOf(SEED.stream().map(Order::id).toList());
        assertThat(body.get(0).get("status").asText()).isEqualTo("NEW");
        assertThat(body.get(9).get("id").asText()).isEqualTo("o-10");
    }

    // -- helpers ------------------------------------------------------------

    private JsonNode getJson(String... params) throws Exception {
        var request = get("/api/orders");
        for (int i = 0; i < params.length; i += 2) {
            request = request.param(params[i], params[i + 1]);
        }
        MvcResult result = api.perform(request).andExpect(status().isOk()).andReturn();
        JsonNode body = JSON.readTree(result.getResponse().getContentAsString(StandardCharsets.UTF_8));
        assertThat(body.isObject()).as("the paged response is an object with items/page/size/total").isTrue();
        return body;
    }

    private static List<String> ids(JsonNode body) {
        List<String> ids = new ArrayList<>();
        if (body.isArray()) {
            body.forEach(order -> ids.add(order.get("id").asText()));
        } else if (body.get("items") != null && body.get("items").isArray()) {
            body.get("items").forEach(order -> ids.add(order.get("id").asText()));
        }
        return ids;
    }

    private static Order order(String id, OrderStatus status) {
        return new Order(id, status, java.math.BigDecimal.TEN);
    }
}
