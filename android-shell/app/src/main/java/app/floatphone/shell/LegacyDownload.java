package app.floatphone.shell;

import java.io.File;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;

/** Android 8/9 public Downloads. Never truncate an older export when names collide. */
final class LegacyDownload {
    final File file;
    final OutputStream stream;

    private LegacyDownload(Path path, OutputStream stream) {
        this.file = path.toFile();
        this.stream = stream;
    }

    static LegacyDownload openNew(File directory, String name) throws IOException {
        if (name.isEmpty() || ".".equals(name) || "..".equals(name)
                || name.indexOf('/') >= 0 || name.indexOf('\\') >= 0) {
            throw new IOException("Invalid download file name");
        }
        Path root = Files.createDirectories(directory.toPath());
        int dot = name.lastIndexOf('.');
        if (dot <= 0 || dot == name.length() - 1) dot = name.length();
        for (int n = 0; n <= 999; n++) {
            String candidate = n == 0 ? name
                    : name.substring(0, dot) + " (" + n + ")" + name.substring(dot);
            Path file = root.resolve(candidate);
            try {
                return new LegacyDownload(file, Files.newOutputStream(file,
                        StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE));
            } catch (FileAlreadyExistsException occupied) {
                // Try the next suffix. Never reopen an occupied name, even after a race.
            }
        }
        throw new IOException("No unused download name available");
    }
}
