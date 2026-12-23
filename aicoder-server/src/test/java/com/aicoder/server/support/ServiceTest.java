package com.aicoder.server.support;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Predicate;
import java.util.stream.Stream;

import com.aicoder.server.task.TaskRepository;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 接口测试的公共部分：随机端口起真实的服务、临时目录里一个独立的数据库，并按客户端的方式
 * 调四个接口。事件有没有入库、任务行是什么，直接查库核对——不信“某个方法被调用过”。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
public abstract class ServiceTest {

    /** How long a real Python worker may take to reach a state.  It starts in
     *  about 4 s here and in 8–10 s in a freshly installed, cold environment
     *  (every module compiled on first import); the wait ends as soon as the
     *  condition holds, so a longer limit costs nothing when things are quick. */
    protected static final Duration SOON = Duration.ofSeconds(30);
    protected static final Duration EVENTUALLY = Duration.ofSeconds(60);

    private static final Map<Class<?>, Env> ENVS = new ConcurrentHashMap<>();

    static {
        // 数据库文件在进程退出前删不掉，所以测试目录留到进程结束。上一轮留下的（一小时以前的）在这里清掉。
        Path temp = Path.of(System.getProperty("java.io.tmpdir"));
        long old = System.currentTimeMillis() - Duration.ofHours(1).toMillis();
        try (var directories = Files.newDirectoryStream(temp, "aicoder-server-*")) {
            for (Path directory : directories) {
                if (Files.getLastModifiedTime(directory).toMillis() < old) {
                    try (var walk = Files.walk(directory)) {
                        for (Path file : walk.sorted(java.util.Comparator.reverseOrder()).toList()) {
                            Files.deleteIfExists(file);
                        }
                    } catch (IOException stillInUse) {
                        // somebody else is using it: leave it
                    }
                }
            }
        } catch (IOException noTempDir) {
            // nothing to clean
        }
    }

    @LocalServerPort
    protected int port;
    @Autowired
    protected TestRestTemplate rest;
    @Autowired
    protected JdbcTemplate jdbc;
    @Autowired
    protected TaskRepository repository;
    @Autowired
    protected ObjectMapper json;

    /** 这个测试类的环境；同一个类只建一次。 */
    protected static Env env(Class<?> testClass) {
        return env(testClass, 1, 2);
    }

    protected static Env env(Class<?> testClass, int concurrency, int queueCapacity) {
        return ENVS.computeIfAbsent(testClass, key -> new Env(key, concurrency, queueCapacity));
    }

    /**
     * 一个测试类的环境：临时目录、四个空的工作区、一份登记文件，和服务的设置。
     * 要样例副本的测试（真实 Python）用 {@link Env#addSample}。
     */
    public static final class Env {
        public final Path root;
        public final Path data;
        public final Path registryFile;
        public final int concurrency;
        public final int queueCapacity;
        public long graceSeconds = 1;
        private final List<Map<String, Object>> entries = new ArrayList<>();
        private final ObjectMapper mapper = new ObjectMapper();

        Env(Class<?> testClass, int concurrency, int queueCapacity) {
            this.concurrency = concurrency;
            this.queueCapacity = queueCapacity;
            try {
                root = Files.createTempDirectory("aicoder-server-" + testClass.getSimpleName() + "-");
                data = Files.createDirectories(root.resolve("data"));
                for (String name : List.of("alpha", "beta", "gamma", "delta")) {
                    Path directory = Files.createDirectories(root.resolve("ws-" + name));
                    entries.add(entry(name, directory, null, null));
                }
                registryFile = root.resolve("workspaces.json");
                writeRegistry();
            } catch (IOException error) {
                throw new java.io.UncheckedIOException(error);
            }
        }

        /** 登记一个样例副本：复制 {@code sample}，指定脚本和额外的环境变量。返回副本的目录。 */
        public Path addSample(String name, Path sample, Path script, Map<String, String> environment)
                throws IOException {
            Path copy = Files.createTempDirectory(root, name + "-copy-");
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
            entries.add(entry(name, copy, script, environment));
            writeRegistry();
            return copy;
        }

        private Map<String, Object> entry(String name, Path path, Path script, Map<String, String> environment) {
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("name", name);
            entry.put("path", path.toString().replace('\\', '/'));
            if (script != null) {
                entry.put("script", script.toString().replace('\\', '/'));
            }
            entry.put("approve", "edit");
            // A test never reads this machine's own AiCoder configuration. Without this a worker
            // with no script found the real key in ~/.aicoder/settings.json (2026-12-23) and
            // called a real model where the test expected "no API key configured".
            Map<String, String> env = new LinkedHashMap<>();
            env.put("AICODER_CONFIG", root.resolve("no-settings.json").toString().replace('\\', '/'));
            if (environment != null) {
                env.putAll(environment);
            }
            entry.put("env", env);
            return entry;
        }

        private void writeRegistry() throws IOException {
            mapper.writerWithDefaultPrettyPrinter().writeValue(registryFile.toFile(), Map.of("workspaces", entries));
        }

        /** 把设置交给 Spring：数据库、登记文件、数据目录、池子的大小、取消的宽限时间。 */
        public void register(DynamicPropertyRegistry registry) {
            // WRITE_DELAY=0，与应用的默认一致：一次提交就是一次落盘
            registry.add("spring.datasource.url", () -> "jdbc:h2:file:"
                    + data.resolve("db").toString().replace('\\', '/') + ";AUTO_SERVER=FALSE;WRITE_DELAY=0");
            registry.add("aicoder.server.registry", registryFile::toString);
            registry.add("aicoder.server.data-dir", data::toString);
            registry.add("aicoder.server.concurrency", () -> concurrency);
            registry.add("aicoder.server.queue-capacity", () -> queueCapacity);
            registry.add("aicoder.server.cancel-grace-seconds", () -> graceSeconds);
            registry.add("aicoder.server.kill-timeout-seconds", () -> 5);
            registry.add("aicoder.server.drain-timeout-seconds", () -> 1);
        }
    }

    // -- the four endpoints, the way a client calls them ------------------------

    protected ResponseEntity<JsonNode> create(String workspace, String goal, String key) {
        return post("/tasks", Map.of("workspace", workspace, "goal", goal, "idempotencyKey", key));
    }

    protected ResponseEntity<JsonNode> createWithHeader(String workspace, String goal, String key) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.set("Idempotency-Key", key);
        return rest.exchange("/tasks", HttpMethod.POST, new HttpEntity<>(
                Map.of("workspace", workspace, "goal", goal), headers), JsonNode.class);
    }

    protected ResponseEntity<JsonNode> post(String path, Object body) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        return rest.exchange(path, HttpMethod.POST, new HttpEntity<>(body, headers), JsonNode.class);
    }

    protected JsonNode task(String id) {
        return rest.getForObject("/tasks/" + id, JsonNode.class);
    }

    protected ResponseEntity<JsonNode> cancel(String id) {
        return rest.postForEntity("/tasks/" + id + "/cancel", null, JsonNode.class);
    }

    protected ResponseEntity<JsonNode> get(String path) {
        return rest.getForEntity(path, JsonNode.class);
    }

    /** 测试之间不留还在运行的任务：下一个测试从一个空闲的池子开始。 */
    @AfterEach
    void quiet() throws InterruptedException {
        assertThat(FakeWorkerLauncher.eventually(EVENTUALLY, () ->
                count("SELECT COUNT(*) FROM tasks WHERE status IN ('QUEUED', 'RUNNING', 'CANCELLING')") == 0))
                .as("no task of this test is still running").isTrue();
    }

    /** 等任务到达终态，返回那时的状态。 */
    protected JsonNode awaitTerminal(String id, Duration timeout) throws InterruptedException {
        assertThat(FakeWorkerLauncher.eventually(timeout, () -> task(id).path("terminal").asBoolean()))
                .as("task %s reaches a terminal state", id).isTrue();
        return task(id);
    }

    /** 等任务满足某个条件。 */
    protected JsonNode await(String id, Duration timeout, Predicate<JsonNode> condition)
            throws InterruptedException {
        assertThat(FakeWorkerLauncher.eventually(timeout, () -> condition.test(task(id))))
                .as("task %s", id).isTrue();
        return task(id);
    }

    // -- what the database holds ------------------------------------------------

    /** 库里这个任务的事件（解析后的 JSON），按序号。 */
    protected List<JsonNode> dbEvents(String id) throws Exception {
        List<JsonNode> events = new ArrayList<>();
        for (String line : jdbc.queryForList("SELECT line FROM task_events WHERE task_id = ? ORDER BY seq",
                String.class, id)) {
            events.add(json.readTree(line));
        }
        return events;
    }

    protected long count(String sql, Object... args) {
        Long value = jdbc.queryForObject(sql, Long.class, args);
        return value == null ? 0 : value;
    }

    protected static String sha256(Path file) throws IOException {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(file)));
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException(error);
        }
    }

    protected static void sleep(Duration duration) throws InterruptedException {
        TimeUnit.MILLISECONDS.sleep(duration.toMillis());
    }

    protected static String read(Path file) throws IOException {
        return Files.readString(file, StandardCharsets.UTF_8);
    }

    /** 一个最小的 SSE 客户端：按行读，攒成一个事件。 */
    public static final class Subscriber implements AutoCloseable {
        private static final String END = "\u0000end";
        private final HttpResponse<Stream<String>> response;
        private final LinkedBlockingQueue<String> lines = new LinkedBlockingQueue<>();
        private final List<Event> received = new ArrayList<>();
        private final AtomicBoolean closed = new AtomicBoolean();

        /** 一条 SSE：{@code id} 是事件的序号，{@code event} 是种类，{@code data} 是 Worker 写的那一行。 */
        public record Event(String id, String event, String data) {
            public long seq() throws Exception {
                return new ObjectMapper().readTree(data).path("seq").asLong();
            }

            public String kind() throws Exception {
                return new ObjectMapper().readTree(data).path("kind").asText();
            }
        }

        protected Subscriber(int port, String path, String lastEventId) throws Exception {
            HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
            HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                    .timeout(Duration.ofSeconds(10)).header("Accept", "text/event-stream").GET();
            if (lastEventId != null) {
                request.header("Last-Event-ID", lastEventId);
            }
            response = client.send(request.build(), HttpResponse.BodyHandlers.ofLines());
            Thread reader = new Thread(() -> {
                try (Stream<String> body = response.body()) {
                    body.forEach(lines::add);
                } catch (IllegalStateException | java.io.UncheckedIOException closedAlready) {
                    // the client closed the stream
                } finally {
                    lines.add(END);
                }
            }, "sse-reader");
            reader.setDaemon(true);
            reader.start();
        }

        /** 下一条事件；流结束了或超时了返回 null。 */
        public Event next(Duration timeout) throws Exception {
            long deadline = System.nanoTime() + timeout.toNanos();
            String id = null;
            String event = null;
            StringBuilder data = new StringBuilder();
            while (true) {
                long remaining = deadline - System.nanoTime();
                String line = remaining <= 0 ? null : lines.poll(remaining, TimeUnit.NANOSECONDS);
                if (line == null || line.equals(END)) {
                    return null;
                }
                if (line.isEmpty()) {
                    if (data.length() > 0 || id != null) {
                        Event next = new Event(id, event, data.toString());
                        received.add(next);
                        return next;
                    }
                    continue;
                }
                if (line.startsWith(":")) {
                    continue;  // a comment: the keep-alive
                }
                int colon = line.indexOf(':');
                String field = colon < 0 ? line : line.substring(0, colon);
                String value = colon < 0 ? "" : line.substring(colon + 1);
                if (value.startsWith(" ")) {
                    value = value.substring(1);
                }
                switch (field) {
                    case "id" -> id = value;
                    case "event" -> event = value;
                    case "data" -> data.append(value).append('\n');
                    default -> { }
                }
            }
        }

        /** 一直读到流结束；返回读到的全部事件。 */
        public List<Event> readToEnd() throws Exception {
            while (next(Duration.ofSeconds(20)) != null) {
                // until the stream ends
            }
            return received();
        }

        public List<Event> received() {
            return List.copyOf(received);
        }

        /** 断开连接（客户端这一侧）。 */
        @Override
        public void close() {
            if (closed.compareAndSet(false, true)) {
                response.body().close();
            }
        }
    }

    protected Subscriber subscribe(String taskId) throws Exception {
        return new Subscriber(port, "/tasks/" + taskId + "/events", null);
    }

    protected Subscriber subscribe(String taskId, String lastEventId) throws Exception {
        return new Subscriber(port, "/tasks/" + taskId + "/events", lastEventId);
    }

    protected Subscriber subscribeAfter(String taskId, long after) throws Exception {
        return new Subscriber(port, "/tasks/" + taskId + "/events?after=" + after, null);
    }
}
