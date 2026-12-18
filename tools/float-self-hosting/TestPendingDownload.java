package app.floatphone.shell;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Exercises the production lifecycle without an Android device, accounts or real backups. */
public final class TestPendingDownload {
    enum Fault { NONE, OPEN_NULL, OPEN_THROW, WRITE, FLUSH, CLOSE, ZERO, MANY, PUBLISH, EMPTY, ABORT, CLEANUP }
    static final class Row extends PendingDownload {
        final Fault fault;
        final List<String> trace = new ArrayList<>();
        final ByteArrayOutputStream stored = new ByteArrayOutputStream();
        boolean closed;
        Row(Fault fault) { this.fault = fault; }
        OutputStream openStream() throws IOException {
            trace.add("open");
            if (fault == Fault.OPEN_THROW) throw new IOException("open");
            if (fault == Fault.OPEN_NULL) return null;
            return new OutputStream() {
                public void write(int b) throws IOException {
                    if (fault == Fault.WRITE) throw new IOException("write");
                    stored.write(b);
                }
                public void flush() throws IOException {
                    if (fault == Fault.FLUSH) throw new IOException("flush");
                }
                public void close() throws IOException {
                    trace.add("close");
                    closed = true;
                    if (fault == Fault.CLOSE) throw new IOException("close");
                }
            };
        }
        int publish() throws IOException {
            require(closed);
            trace.add("publish");
            if (fault == Fault.PUBLISH || fault == Fault.CLEANUP) throw new IOException("publish");
            if (fault == Fault.ZERO) return 0;
            if (fault == Fault.MANY) return 2;
            return 1;
        }
        void discard() throws IOException {
            trace.add("discard");
            if (fault == Fault.CLEANUP) throw new IOException("delete");
        }
    }
    static void require(boolean ok) { if (!ok) throw new AssertionError(); }
    static void exercise(boolean chunk, Fault fault) throws Exception {
        Row row = new Row(fault), oldRow = new Row(Fault.NONE);
        boolean success = false;
        String error = null;
        try {
            OutputStream out = row.open();
            if (chunk) {
                if (fault == Fault.ABORT) {
                    out.close();
                    row.discardQuietly();
                } else {
                    if (fault != Fault.EMPTY) try {
                        out.write(17);
                        out.write(42);
                    } catch (IOException ex) {
                        // A rejected append is followed by abort by the caller.
                        out.close(); row.discardQuietly(); throw ex;
                    }
                    row.complete(out, s -> {
                        if (fault == Fault.EMPTY) throw new IllegalStateException("empty");
                        s.flush();
                    });
                    success = true;
                }
            } else {
                row.complete(out, s -> s.write(new byte[]{17,42}));
                success = true;
            }
        } catch (IOException | IllegalStateException ex) { error = ex.getMessage(); }
        List<String> expected = new ArrayList<>();
        expected.add("open");
        if (fault != Fault.OPEN_NULL && fault != Fault.OPEN_THROW) expected.add("close");
        if (Arrays.asList(Fault.NONE, Fault.PUBLISH, Fault.ZERO, Fault.MANY, Fault.CLEANUP).contains(fault)) {
            expected.add("publish");
        }
        if (fault != Fault.NONE) expected.add("discard");
        if (!row.trace.equals(expected)) throw new AssertionError(chunk+" "+fault+": "+row.trace+" != "+expected);
        require(success == (fault == Fault.NONE));
        require(oldRow.trace.isEmpty());
        if (success) require(Arrays.equals(row.stored.toByteArray(),new byte[]{17,42}));
        if (fault == Fault.CLEANUP) require("publish".equals(error)); // cleanup must not mask original outcome
    }
    public static void main(String[] args) throws Exception {
        int count = 0;
        for (boolean chunk : new boolean[]{false, true}) {
            for (Fault fault : Fault.values()) {
                if (!chunk && (fault == Fault.FLUSH || fault == Fault.EMPTY || fault == Fault.ABORT)) continue;
                exercise(chunk,fault); count++;
            }
        }
        System.out.println("PASS "+count+" synthetic whole/streamed publication scenarios");
    }
}
