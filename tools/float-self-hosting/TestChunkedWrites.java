package app.floatphone.shell;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

public final class TestChunkedWrites {
    private static void check(boolean ok) { if (!ok) throw new AssertionError(); }
    private static final class Item {
        final AtomicInteger disposals = new AtomicInteger();
        boolean badClose;
        void discard() {
            check(disposals.incrementAndGet() == 1);
            if (badClose) throw new IllegalStateException("synthetic cleanup failure");
        }
    }

    public static void main(String[] ignored) throws Exception {
        ChunkedWrites<Item> owner = new ChunkedWrites<>(Item::discard);
        Item completed = new Item(), cancelled = new Item(), open = new Item(),
            other = new Item(), duplicate = new Item(), bad = new Item();
        bad.badClose = true;
        check(owner.accepting());
        check(owner.register("ok", completed)); check(owner.take("ok") == completed);
        check(owner.register("abort", cancelled)); owner.take("abort").discard();
        check(owner.register("one", open)); check(owner.register("two", other));
        check(owner.register("bad-close", bad));
        check(!owner.register("one", duplicate) && duplicate.disposals.get() == 1);
        check(owner.get("one") == open);
        Runnable cleanup = owner.stop();
        check(!owner.accepting() && cleanup != null && owner.get("one") == null);
        check(owner.take("two") == null && owner.stop() == null);
        Item late = new Item();
        check(!owner.register("late", late) && late.disposals.get() == 1);
        check(open.disposals.get() == 0 && other.disposals.get() == 0);
        cleanup.run();
        check(open.disposals.get() == 1 && other.disposals.get() == 1 && bad.disposals.get() == 1);
        check(completed.disposals.get() == 0 && cancelled.disposals.get() == 1);
        // Contend teardown with register + finish. Exactly one side owns each staged item.
        for (int i = 0; i < 200; i++) {
            ChunkedWrites<Item> x = new ChunkedWrites<>(Item::discard);
            Item item = new Item();
            CountDownLatch start = new CountDownLatch(1);
            AtomicReference<Throwable> failure = new AtomicReference<>();
            AtomicInteger finished = new AtomicInteger();
            Thread writer = new Thread(() -> {
                try {
                    start.await();
                    if (x.register("x", item) && x.take("x") != null) finished.incrementAndGet();
                } catch (Throwable t) { failure.set(t); }
            });
            writer.start();
            start.countDown();
            Runnable stopped = x.stop();
            if (stopped != null) stopped.run();
            writer.join();
            if (failure.get() != null) throw new AssertionError(failure.get());
            check(finished.get() + item.disposals.get() == 1 && x.get("x") == null);
        }
        System.out.println("PASS: teardown, late opens, collisions, cleanup failure, ownership + 200 races");
    }
}
