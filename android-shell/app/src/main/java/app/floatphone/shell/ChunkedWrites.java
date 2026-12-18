package app.floatphone.shell;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;

/** Ownership of in-flight downloads belonging to exactly one Activity. */
final class ChunkedWrites<T> {
    private final Map<String, T> active = new HashMap<>();
    private final Consumer<T> discard;
    private boolean stopped;

    ChunkedWrites(Consumer<T> discard) { this.discard = discard; }
    synchronized boolean accepting() { return !stopped; }
    synchronized T get(String token) { return active.get(token); }
    // On success the caller alone owns completion (or abort) from this point.
    synchronized T take(String token) { return active.remove(token); }

    boolean register(String token, T item) {
        synchronized (this) {
            if (!stopped && !active.containsKey(token)) {
                active.put(token, item);
                return true;
            }
        }
        discardQuietly(item); // Late open or token collision, never remove an existing download.
        return false;
    }

    /** Stops new registrations immediately. Run returned cleanup outside the UI thread. */
    synchronized Runnable stop() {
        stopped = true;
        if (active.isEmpty()) return null;
        List<T> abandoned = new ArrayList<>(active.values());
        active.clear();
        return () -> { for (T item : abandoned) discardQuietly(item); };
    }

    private void discardQuietly(T item) {
        try { discard.accept(item); } catch (RuntimeException ignored) { /* Try the remaining items. */ }
    }
}
