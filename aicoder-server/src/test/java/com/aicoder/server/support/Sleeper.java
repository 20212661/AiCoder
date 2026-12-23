package com.aicoder.server.support;

import java.io.File;
import java.util.List;

/** 一个会一直睡着的进程，和找到这个 JVM 的办法——测试里用来扮演“Worker 启动的进程”。 */
public final class Sleeper {

    private Sleeper() {
    }

    /** {@code Sleeper 秒数 [--child]}：睡这么久；带 {@code --child} 时先启动一个同样的子进程。 */
    public static void main(String[] args) throws Exception {
        if (args.length > 1 && "--child".equals(args[1])) {
            new ProcessBuilder(javaBin(), "-cp", testClasspath(), Sleeper.class.getName(), args[0]).inheritIO().start();
        }
        Thread.sleep(Long.parseLong(args[0]) * 1000);
    }

    /** 当前 JVM 的可执行文件。 */
    public static String javaBin() {
        File binary = new File(System.getProperty("java.home"), "bin" + File.separator
                + (System.getProperty("os.name", "").startsWith("Windows") ? "java.exe" : "java"));
        return binary.isFile() ? binary.getPath() : "java";
    }

    /** 测试进程的类路径：surefire 把真正的类路径放在这个属性里。 */
    public static String testClasspath() {
        String classpath = System.getProperty("surefire.test.class.path");
        return classpath != null ? classpath : System.getProperty("java.class.path");
    }

    /** 起一个睡着的进程，可选地带一个子进程。 */
    public static Process start(String seconds, boolean withChild) throws java.io.IOException {
        List<String> argv = new java.util.ArrayList<>(List.of(javaBin(), "-cp", testClasspath(), Sleeper.class.getName(), seconds));
        if (withChild) {
            argv.add("--child");
        }
        return new ProcessBuilder(argv).start();
    }
}
