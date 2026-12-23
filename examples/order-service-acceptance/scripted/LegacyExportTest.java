package com.example.orders;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

/** 报表导出，和订单查询无关。 */
class LegacyExportTest {

    @Test
    void csvHeaderUsesSemicolons() {
        assertThat("id,status").isEqualTo("id;status");
    }
}
