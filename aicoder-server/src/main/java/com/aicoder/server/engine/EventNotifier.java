package com.aicoder.server.engine;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentMap;
import java.util.function.Consumer;

import org.springframework.stereotype.Component;

/**
 * “任务有新东西了”的提醒。只是叫醒订阅者去读库——事件永远从库里按序号读，不经过这里，
 * 所以这里丢一次提醒也不会丢事件（订阅者每次醒来都从库里读）。
 */
@Component
public class EventNotifier {

    private final ConcurrentMap<String, Set<Consumer<String>>> listeners = new ConcurrentHashMap<>();

    /** 订阅；返回取消订阅的函数。 */
    public Runnable subscribe(String taskId, Consumer<String> listener) {
        Set<Consumer<String>> set = listeners.computeIfAbsent(taskId, key -> ConcurrentHashMap.newKeySet());
        set.add(listener);
        return () -> {
            set.remove(listener);
            listeners.computeIfPresent(taskId, (key, remaining) -> remaining.isEmpty() ? null : remaining);
        };
    }

    public void wake(String taskId) {
        Set<Consumer<String>> set = listeners.get(taskId);
        if (set != null) {
            set.forEach(listener -> listener.accept(taskId));
        }
    }
}
