package com.aicoder.server.support;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.context.annotation.Primary;

/** 用假 Worker 的测试：假的启动器顶替了真的，其余一切都是真实实现（库、池、接口、SSE）。 */
@Import(FakeServiceTest.FakeWorkers.class)
public abstract class FakeServiceTest extends ServiceTest {

    @Autowired
    protected FakeWorkerLauncher fake;

    /** 假的启动器作为主启动器。 */
    @TestConfiguration(proxyBeanMethods = false)
    public static class FakeWorkers {
        @Bean
        @Primary
        public FakeWorkerLauncher fakeWorkerLauncher() {
            return new FakeWorkerLauncher();
        }
    }
}
