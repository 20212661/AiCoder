package com.aicoder.server.engine;

import java.io.IOException;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.BooleanSupplier;
import java.util.stream.Stream;

import com.aicoder.server.AicoderServerApplication;
import com.aicoder.server.support.Sleeper;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * W7-5 的后半句：重启 Java 服务。真实的服务进程——启动、被强制结束（没有任何收尾）、在同一个
 * 数据库上再启动。通过条件：没有可信终态的任务标 interrupted，不自动重新提交，查询可见最后事件与原因。
 *
 * <p>不在测试进程里跑服务：服务崩溃时什么都不该执行，而进程内的上下文一关闭就会走收尾逻辑。
 */
class ServiceRestartTest {

    private static final HttpClient HTTP = HttpClient.newHttpClient();
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Path SAMPLES = Path.of("samples").toAbsolutePath();
    private static final Duration STARTUP = Duration.ofSeconds(90);
    private static final String GOAL = "divider.py 的 divide(a, b) 没有参数校验：b 为 0 时抛出 ValueError('b must not be zero')。";
    private static final String BROKEN = "def divide(a, b):\n    return a / b\n";

    private static Path root;
    private static Path data;
    private static Path registryFile;
    private static Path holdCopy;
    private static Path fixCopy;
    private static int port;

    @BeforeAll
    static void prepare() throws Exception {
        root = Files.createTempDirectory("aicoder-server-restart-");
        data = Files.createDirectories(root.resolve("data"));
        holdCopy = copyOf(SAMPLES.resolve("divider-a"));
        fixCopy = copyOf(SAMPLES.resolve("divider-a"));
        registryFile = root.resolve("workspaces.json");
        JSON.writerWithDefaultPrettyPrinter().writeValue(registryFile.toFile(), Map.of("workspaces", List.of(
                entry("hold", holdCopy, SAMPLES.resolve("scripts/divider-a.hold.json")),   // a 20-second pause
                entry("fix", fixCopy, SAMPLES.resolve("scripts/divider-a.fix.json")))));
        try (ServerSocket socket = new ServerSocket(0)) {
            port = socket.getLocalPort();
        }
    }

    @AfterAll
    static void cleanUp() throws IOException {
        if (!passed) {
            System.out.println("ServiceRestartTest kept its artifacts in " + root);   // the two service logs are there
            return;
        }
        // On Windows a handle on a log file can outlive the process that wrote it
        // by a moment — the service that has just ended, a virus scanner reading the
        // new file — so the deletion is retried for a while before it is a failure.
        IOException last = null;
        for (int attempt = 0; attempt < 50 && Files.exists(root); attempt++) {
            try (Stream<Path> walk = Files.walk(root)) {
                for (Path path : walk.sorted(java.util.Comparator.reverseOrder()).toList()) {
                    Files.deleteIfExists(path);
                }
                return;
            } catch (IOException e) {
                last = e;
                try {
                    Thread.sleep(200);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
        }
        if (last != null && Files.exists(root)) {
            throw last;
        }
    }

    private static boolean passed;

    @Test
    void aServiceThatIsKilledAndRestartedMarksWhatWasRunningAsInterruptedAndEndsTheOrphan() throws Exception {
        Process first = start(1);
        String running;
        String queued;
        long workerPid;
        long eventsBefore;
        long lastSeqBefore;
        try {
            awaitHealth();
            running = post("/tasks", request("hold", "restart-1")).body().path("id").asText();
            // the worker is inside its pause: the first write is on disk and the waiting command has started
            await(() -> {
                JsonNode task = taskNow(running);
                return Files.exists(holdCopy.resolve("a.txt"))
                        && "op_started".equals(task.path("lastEventKind").asText())
                        && task.path("lastSeq").asLong() >= 15;
            }, STARTUP);
            workerPid = task(running).path("workerPid").asLong();
            queued = post("/tasks", request("fix", "restart-2")).body().path("id").asText();
            assertThat(task(queued).path("status").asText()).isEqualTo("queued");
            eventsBefore = task(running).path("eventCount").asLong();
            lastSeqBefore = task(running).path("lastSeq").asLong();

            // a crash: the service process is ended from outside; nothing of it gets to run
            first.destroyForcibly();
            first.waitFor();
            assertThat(ProcessHandle.of(workerPid)).as("the worker outlived the service").isPresent();
            assertThat(Files.exists(holdCopy.resolve("b.txt"))).isFalse();
        } finally {
            first.destroyForcibly();
        }

        Process second = start(2);
        try {
            awaitHealth();
            JsonNode interrupted = task(running);
            assertThat(interrupted.path("status").asText()).as("the running task after the restart: %s", interrupted)
                    .isEqualTo("interrupted");
            assertThat(interrupted.path("finishReason").asText()).isEqualTo("service_restarted");
            assertThat(interrupted.path("reason").asText()).contains("服务重启").contains("Worker 进程还在运行，已结束它")
                    .contains("不会自动重新提交");
            JsonNode neverStarted = task(queued);
            assertThat(neverStarted.path("status").asText()).isEqualTo("interrupted");
            assertThat(neverStarted.path("reason").asText()).contains("还在排队").contains("不会自动重新提交");
            assertThat(neverStarted.path("workerPid").isNull()).isTrue();

            // the orphan is gone, and it never got to its second write
            assertThat(await(() -> ProcessHandle.of(workerPid).isEmpty(), Duration.ofSeconds(20)))
                    .as("the worker the old instance started").isTrue();
            Thread.sleep(1000);
            assertThat(Files.exists(holdCopy.resolve("b.txt"))).isFalse();
            assertThat(Files.readString(fixCopy.resolve("divider.py"), StandardCharsets.UTF_8)).isEqualTo(BROKEN);

            // what was written before the crash can still be read, in order; nothing was run again
            JsonNode stable = task(running);
            assertThat(stable.path("eventCount").asLong()).isEqualTo(eventsBefore);
            assertThat(stable.path("lastSeq").asLong()).isEqualTo(lastSeqBefore);
            assertThat(stable.path("lastEventKind").asText()).isEqualTo("op_started");
            assertThat(sseIds("/tasks/" + running + "/events"))
                    .containsExactlyElementsOf(java.util.stream.LongStream.rangeClosed(1, lastSeqBefore)
                            .mapToObj(Long::toString).toList());
            assertThat(post("/tasks", request("hold", "restart-1")).status())
                    .as("the same request after the restart is a replay, not a second run").isEqualTo(200);
            assertThat(task(running).path("version").asLong()).isEqualTo(stable.path("version").asLong());
            passed = true;
        } finally {
            second.destroy();
            if (!second.waitFor(20, java.util.concurrent.TimeUnit.SECONDS)) {
                second.destroyForcibly();
                second.waitFor();   // its log file is not released before it is gone
            }
        }
    }

    // -- a real service process --------------------------------------------------

    private static Process start(int generation) throws IOException {
        Path log = root.resolve("service-" + generation + ".log");
        List<String> argv = List.of(Sleeper.javaBin(), "-cp", Sleeper.testClasspath(),
                AicoderServerApplication.class.getName(),
                "--server.port=" + port, "--server.address=127.0.0.1",
                "--spring.datasource.url=jdbc:h2:file:" + data.resolve("db").toString().replace('\\', '/')
                        + ";AUTO_SERVER=FALSE;WRITE_DELAY=0",
                "--aicoder.server.registry=" + registryFile,
                "--aicoder.server.data-dir=" + data,
                "--aicoder.server.concurrency=1", "--aicoder.server.queue-capacity=2",
                "--spring.main.banner-mode=off",
                "--logging.level.root=WARN", "--logging.level.com.aicoder.server=INFO");
        return new ProcessBuilder(argv).redirectErrorStream(true).redirectOutput(log.toFile())
                .directory(Path.of("").toAbsolutePath().toFile()).start();
    }

    private static Map<String, Object> entry(String name, Path path, Path script) {
        Map<String, Object> entry = new LinkedHashMap<>();
        entry.put("name", name);
        entry.put("path", path.toString().replace('\\', '/'));
        entry.put("script", script.toString().replace('\\', '/'));
        entry.put("approve", "edit");
        return entry;
    }

    private static Map<String, Object> request(String workspace, String key) {
        return Map.of("workspace", workspace, "goal", GOAL, "idempotencyKey", key);
    }

    private static Path copyOf(Path sample) throws IOException {
        Path copy = Files.createTempDirectory(root, sample.getFileName() + "-copy-");
        try (Stream<Path> walk = Files.walk(sample)) {
            for (Path source : (Iterable<Path>) walk::iterator) {
                Path target = copy.resolve(sample.relativize(source).toString());
                if (Files.isDirectory(source)) {
                    Files.createDirectories(target);
                } else {
                    Files.copy(source, target);
                }
            }
        }
        return copy;
    }

    // -- a client ----------------------------------------------------------------

    private record Answer(int status, JsonNode body) {
    }

    private static JsonNode task(String id) throws Exception {
        return send("GET", "/tasks/" + id, null).body();
    }

    /** 同上，供不能抛受检异常的 lambda 用。 */
    private static JsonNode taskNow(String id) {
        try {
            return task(id);
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private static Answer post(String path, Object body) throws Exception {
        return send("POST", path, body);
    }

    private static Answer send(String method, String path, Object body) throws Exception {
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .timeout(Duration.ofSeconds(20));
        if (body == null) {
            request.method(method, HttpRequest.BodyPublishers.noBody());
        } else {
            request.header("Content-Type", "application/json")
                    .method(method, HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(body)));
        }
        HttpResponse<String> response = HTTP.send(request.build(), HttpResponse.BodyHandlers.ofString());
        String text = response.body();
        return new Answer(response.statusCode(), text == null || text.isBlank() ? JSON.createObjectNode()
                : JSON.readTree(text));
    }

    /** 一次完整的订阅读到流结束，返回每条事件的序号。 */
    private static List<String> sseIds(String path) throws Exception {
        HttpResponse<Stream<String>> response = HTTP.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .timeout(Duration.ofSeconds(20)).header("Accept", "text/event-stream").GET().build(),
                HttpResponse.BodyHandlers.ofLines());
        List<String> ids = new ArrayList<>();
        try (Stream<String> lines = response.body()) {
            lines.filter(line -> line.startsWith("id:")).forEach(line -> ids.add(line.substring(3).strip()));
        }
        return ids;
    }

    private static void awaitHealth() throws Exception {
        assertThat(await(() -> up(), STARTUP)).as("the service answers /health").isTrue();
    }

    private static boolean up() {
        try {
            return send("GET", "/health", null).status() == 200;
        } catch (Exception notYet) {
            return false;
        }
    }

    private static boolean await(BooleanSupplier condition, Duration timeout) throws InterruptedException {
        long deadline = System.nanoTime() + timeout.toNanos();
        while (System.nanoTime() < deadline) {
            try {
                if (condition.getAsBoolean()) {
                    return true;
                }
            } catch (RuntimeException notYet) {
                // the service is not up yet
            }
            Thread.sleep(100);
        }
        return false;
    }
}
