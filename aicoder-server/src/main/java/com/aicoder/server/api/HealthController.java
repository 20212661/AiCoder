package com.aicoder.server.api;

import java.util.Map;

import com.aicoder.server.workspace.Workspace;
import com.aicoder.server.workspace.WorkspaceRegistry;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/** 启动好了没有、登记了哪些工作区——只给名称，不给路径。 */
@RestController
public class HealthController {

    private final WorkspaceRegistry registry;

    public HealthController(WorkspaceRegistry registry) {
        this.registry = registry;
    }

    @GetMapping("/health")
    public Map<String, Object> health() {
        return Map.of("status", "ok", "service", "aicoder-server",
                "workspaces", registry.all().stream().map(Workspace::name).sorted().toList());
    }
}
