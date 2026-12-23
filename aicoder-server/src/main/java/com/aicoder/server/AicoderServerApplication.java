package com.aicoder.server;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;

/**
 * AiCoder 任务服务（W7）：替本机客户端提交、订阅、取消 {@code aicoder exec} 任务，
 * 并解释进程为什么这样结束。单机、单库、一个有界执行池，每个任务一个 Python 子进程。
 */
@SpringBootApplication
@ConfigurationPropertiesScan("com.aicoder.server.config")
public class AicoderServerApplication {

    public static void main(String[] args) {
        SpringApplication.run(AicoderServerApplication.class, args);
    }
}
