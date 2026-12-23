package com.example.orders;

import java.util.List;

/**
 * 一页订单。{@code total} 是筛选条件下的总数，不是本页条数；
 * {@code totalPages()} 由总数和每页大小推出。
 */
public record OrderPage(List<Order> items, int page, int size, int total) {

    public int totalPages() {
        return size <= 0 ? 0 : (total + size - 1) / size;
    }

    public boolean hasNext() {
        return page + 1 < totalPages();
    }
}
