package io.liveharness.gateway;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Incremental zero-dependency HTTP/1.1 request parser supporting persistent keep-alive connections
 * and partial TCP reads over non-blocking NIO SocketChannels.
 */
public final class HttpParser {

    public static final class HttpRequest {
        public final String method;
        public final String rawTarget;
        public final String path;
        public final String query;
        public final String version;
        public final Map<String, String> headers;
        public final byte[] body;

        public HttpRequest(
                String method,
                String rawTarget,
                String version,
                Map<String, String> headers,
                byte[] body) {
            this.method = method;
            this.rawTarget = rawTarget;
            int qIdx = rawTarget.indexOf('?');
            if (qIdx >= 0) {
                this.path = rawTarget.substring(0, qIdx);
                this.query = rawTarget.substring(qIdx + 1);
            } else {
                this.path = rawTarget;
                this.query = "";
            }
            this.version = version;
            this.headers = headers;
            this.body = body;
        }

        public String header(String lowerName) {
            return headers.get(lowerName.toLowerCase(Locale.ROOT));
        }

        public boolean wantsClose() {
            String conn = header("connection");
            if (conn != null) {
                if ("close".equalsIgnoreCase(conn.trim())) {
                    return true;
                }
                if ("keep-alive".equalsIgnoreCase(conn.trim())) {
                    return false;
                }
            }
            return "HTTP/1.0".equalsIgnoreCase(version);
        }
    }

    private byte[] buffer = new byte[8192];
    private int length = 0;

    public void append(ByteBuffer src) {
        int remaining = src.remaining();
        if (remaining <= 0) {
            return;
        }
        ensureCapacity(length + remaining);
        src.get(buffer, length, remaining);
        length += remaining;
    }

    private void ensureCapacity(int required) {
        if (required <= buffer.length) {
            return;
        }
        int newCap = Math.max(required, buffer.length * 2);
        buffer = Arrays.copyOf(buffer, newCap);
    }

    public HttpRequest pollRequest() {
        int headerEnd = findHeaderEnd();
        if (headerEnd < 0) {
            return null;
        }

        String headerText = new String(buffer, 0, headerEnd, StandardCharsets.ISO_8859_1);
        String[] lines = headerText.split("\r\n");
        if (lines.length == 0) {
            consume(headerEnd + 4);
            return null;
        }

        String[] reqLine = lines[0].split(" ");
        if (reqLine.length < 3) {
            throw new IllegalArgumentException("Malformed HTTP request line: " + lines[0]);
        }
        String method = reqLine[0].trim().toUpperCase(Locale.ROOT);
        String rawTarget = reqLine[1].trim();
        String version = reqLine[2].trim();

        Map<String, String> headers = new LinkedHashMap<>();
        int contentLength = 0;
        for (int i = 1; i < lines.length; i++) {
            String line = lines[i];
            int colon = line.indexOf(':');
            if (colon > 0) {
                String name = line.substring(0, colon).trim().toLowerCase(Locale.ROOT);
                String val = line.substring(colon + 1).trim();
                headers.put(name, val);
                if ("content-length".equals(name)) {
                    try {
                        long parsedLen = Long.parseLong(val);
                        if (parsedLen < 0 || parsedLen > 16L * 1024L * 1024L) {
                            throw new IllegalArgumentException("Invalid or oversized Content-Length: " + val);
                        }
                        contentLength = (int) parsedLen;
                    } catch (NumberFormatException ignored) {
                        contentLength = 0;
                    }
                }
            }
        }

        int totalNeeded = headerEnd + 4 + contentLength;
        if (length < totalNeeded) {
            return null; // Wait for rest of body
        }

        byte[] body = Arrays.copyOfRange(buffer, headerEnd + 4, totalNeeded);
        consume(totalNeeded);
        return new HttpRequest(method, rawTarget, version, headers, body);
    }

    private int findHeaderEnd() {
        for (int i = 0; i <= length - 4; i++) {
            if (buffer[i] == '\r'
                    && buffer[i + 1] == '\n'
                    && buffer[i + 2] == '\r'
                    && buffer[i + 3] == '\n') {
                return i;
            }
        }
        return -1;
    }

    private void consume(int bytes) {
        int left = length - bytes;
        if (left > 0) {
            System.arraycopy(buffer, bytes, buffer, 0, left);
        }
        length = Math.max(0, left);
    }
}
