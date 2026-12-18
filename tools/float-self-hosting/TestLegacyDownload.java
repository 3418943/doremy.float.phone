package app.floatphone.shell;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.stream.Stream;

/** No Android device, user data, network or third-party test runner required. */
public final class TestLegacyDownload {
    static void check(boolean ok) { if (!ok) throw new AssertionError(); }
    static Path save(Path directory, String name, byte[] bytes) throws IOException {
        LegacyDownload file = LegacyDownload.openNew(directory.toFile(), name);
        try (var stream = file.stream) { stream.write(bytes); }
        return file.file.toPath();
    }
    static void refused(Callable<?> action) throws Exception {
        try { action.call(); } catch (IOException expected) { return; }
        throw new AssertionError("Expected refusal");
    }
    public static void main(String[] args) throws Exception {
        Path root = Files.createTempDirectory("float-legacy-download-");
        try {
            Path dir = root.resolve("Downloads");
            byte[] first = {1,2,3,4}, second = {5,6};
            Path original = save(dir,"小手机.zip",first);
            Path other = save(dir,"小手机.zip",second);
            check(original.getFileName().toString().equals("小手机.zip"));
            check(other.getFileName().toString().equals("小手机 (1).zip"));
            check(Arrays.equals(Files.readAllBytes(original),first));
            check(Arrays.equals(Files.readAllBytes(other),second));

            LegacyDownload interrupted = LegacyDownload.openNew(dir.toFile(),"小手机.zip");
            try (var stream = interrupted.stream) { stream.write(7); }
            check(interrupted.file.delete());
            check(Arrays.equals(Files.readAllBytes(original),first));
            check(Arrays.equals(Files.readAllBytes(other),second));

            for (String name : new String[]{"无后缀",".隐藏","多.重.后缀"}) {
                save(dir,name,first);
                Path copy = save(dir,name,second);
                String want = name.equals("多.重.后缀") ? "多.重 (1).后缀" : name+" (1)";
                check(copy.getFileName().toString().equals(want));
            }
            refused(() -> LegacyDownload.openNew(original.toFile(),"no.zip"));
            for (String invalid : new String[]{"", ".", "..", "a/b", "a\\b"}) {
                refused(() -> LegacyDownload.openNew(dir.toFile(),invalid));
            }

            final int count = 16;
            CountDownLatch ready = new CountDownLatch(count), start = new CountDownLatch(1);
            ExecutorService pool = Executors.newFixedThreadPool(count);
            try {
                List<Future<Path>> futures = new ArrayList<>();
                for (int i = 0; i < count; i++) {
                    final byte marker = (byte)i;
                    futures.add(pool.submit(() -> {
                        ready.countDown(); start.await();
                        return save(dir,"并发.zip",new byte[]{marker});
                    }));
                }
                ready.await(); start.countDown();
                Set<Path> unique = new HashSet<>();
                for (int i = 0; i < count; i++) {
                    Path actual = futures.get(i).get();
                    check(unique.add(actual));
                    check(Arrays.equals(Files.readAllBytes(actual),new byte[]{(byte)i}));
                }
            } finally { start.countDown(); pool.shutdownNow(); }

            Path full = Files.createDirectory(root.resolve("full"));
            for (int i = 0; i <= 999; i++) {
                Files.write(full.resolve(i == 0 ? "same.zip" : "same ("+i+").zip"),first);
            }
            refused(() -> LegacyDownload.openNew(full.toFile(),"same.zip"));
            try (Stream<Path> files = Files.list(full)) {
                List<Path> all = files.toList();
                check(all.size()==1000);
                for(Path file:all) check(Arrays.equals(Files.readAllBytes(file),first));
            }
            System.out.println("PASS no overwrite on collision/abort, 16 concurrent saves, 1000 occupied names, invalid names and unusable directory");
        } finally {
            try (Stream<Path> paths = Files.walk(root)) {
                for (Path path:paths.sorted(Comparator.reverseOrder()).toList()) Files.delete(path);
            }
        }
    }
}
