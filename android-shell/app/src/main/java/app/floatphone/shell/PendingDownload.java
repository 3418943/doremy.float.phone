package app.floatphone.shell;

import java.io.IOException;
import java.io.OutputStream;

/** A newly inserted MediaStore item. The Android binding captures only its own item URI. */
abstract class PendingDownload {
    abstract OutputStream openStream() throws IOException;
    abstract int publish() throws IOException;
    abstract void discard() throws IOException;

    interface Write { void write(OutputStream stream) throws IOException; }

    final OutputStream open() throws IOException {
        boolean opened = false;
        try {
            OutputStream stream = openStream();
            if (stream == null) throw new IOException("Download stream unavailable");
            opened = true;
            return stream;
        } finally {
            if (!opened) discardQuietly();
        }
    }

    /** Close first: a write, flush or close failure must never be followed by publication. */
    final void complete(OutputStream stream, Write write) throws IOException {
        boolean confirmed = false;
        try {
            try (OutputStream output = stream) { write.write(output); }
            if (publish() != 1) throw new IOException("Download publication not confirmed");
            confirmed = true;
        } finally {
            if (!confirmed) discardQuietly();
        }
    }

    final void discardQuietly() {
        try { discard(); } catch (Exception ignored) {
            // Cleanup is best effort; never turn a failed export into success.
        }
    }
}
