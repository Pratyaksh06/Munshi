package app.munshi;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Locale;

import javax.net.ssl.HttpsURLConnection;

/** The two calls the app makes to your Munshi server. HTTPS only; no other host is contacted. */
final class Api {
    private static final int TIMEOUT_MS = 20_000;

    private Api() {}

    static final class HttpError extends IOException {
        final int status;

        HttpError(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    static final class Linked {
        final String token;
        final long sinceMillis;

        Linked(String token, long sinceMillis) {
            this.token = token;
            this.sinceMillis = sinceMillis;
        }
    }

    /** "https://my-pc.tail1234.ts.net" from what the user typed, or null if it isn't one. */
    static String normaliseServer(String typed) {
        if (typed == null) return null;
        String s = typed.trim();
        if (s.isEmpty()) return null;
        if (!s.contains("://")) s = "https://" + s;
        try {
            URI uri = new URI(s);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null) return null;
            if (uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null) return null;
            String path = uri.getPath();
            if (path != null && !path.isEmpty() && !"/".equals(path)) return null;
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            return uri.getPort() > 0 ? "https://" + host + ":" + uri.getPort() : "https://" + host;
        } catch (URISyntaxException e) {
            return null;
        }
    }

    /**
     * Whether {@code url} is a page of the linked server: the same scheme (https), host and port.
     * Another port on the same host is another service, and "no port" means 443.
     */
    static boolean sameOrigin(String server, String url) {
        try {
            URI a = new URI(server);
            URI b = new URI(url);
            if (!"https".equalsIgnoreCase(a.getScheme()) || !"https".equalsIgnoreCase(b.getScheme())) {
                return false;
            }
            if (a.getHost() == null || b.getHost() == null) return false;
            return a.getHost().equalsIgnoreCase(b.getHost()) && portOf(a) == portOf(b);
        } catch (URISyntaxException e) {
            return false;
        }
    }

    private static int portOf(URI uri) {
        return uri.getPort() == -1 ? 443 : uri.getPort();
    }

    static Linked claim(String server, String code, String name) throws IOException {
        try {
            JSONObject body = new JSONObject().put("code", code).put("name", name);
            JSONObject res = new JSONObject(post(server + "/api/devices/claim", body.toString(), null));
            long since;
            try {
                since = OffsetDateTime.parse(res.getString("since")).toInstant().toEpochMilli();
            } catch (DateTimeParseException e) {
                since = System.currentTimeMillis() - 30L * 24 * 3600 * 1000;
            }
            return new Linked(res.getString("token"), since);
        } catch (JSONException e) {
            throw new IOException("unexpected answer from the server", e);
        }
    }

    /** Send a batch; returns how many the server stored as new. */
    static int upload(String server, String token, List<Store.Message> batch) throws IOException {
        try {
            JSONArray messages = new JSONArray();
            for (Store.Message m : batch) {
                messages.put(new JSONObject()
                        .put("sender", m.sender)
                        .put("body", m.body)
                        .put("received_at", Instant.ofEpochMilli(m.receivedAt).toString()));
            }
            String json = new JSONObject().put("messages", messages).toString();
            JSONObject res = new JSONObject(post(server + "/api/sms", json, token));
            return res.optInt("stored", 0);
        } catch (JSONException e) {
            throw new IOException("unexpected answer from the server", e);
        }
    }

    private static String post(String url, String json, String token) throws IOException {
        URL u = new URL(url);
        if (!"https".equals(u.getProtocol())) throw new IOException("only HTTPS is allowed");
        HttpsURLConnection c = (HttpsURLConnection) u.openConnection();
        try {
            c.setConnectTimeout(TIMEOUT_MS);
            c.setReadTimeout(TIMEOUT_MS);
            c.setInstanceFollowRedirects(false);
            c.setUseCaches(false);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.setRequestProperty("Accept", "application/json");
            if (token != null) c.setRequestProperty("Authorization", "Bearer " + token);
            byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
            c.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream out = c.getOutputStream()) {
                out.write(bytes);
            }
            int status = c.getResponseCode();
            if (status / 100 != 2) {
                throw new HttpError(status, readAll(c.getErrorStream()));
            }
            return readAll(c.getInputStream());
        } finally {
            c.disconnect();
        }
    }

    private static String readAll(InputStream in) throws IOException {
        if (in == null) return "";
        try (InputStream stream = in; ByteArrayOutputStream buf = new ByteArrayOutputStream()) {
            byte[] chunk = new byte[8192];
            int n;
            int total = 0;
            while ((n = stream.read(chunk)) > 0) {
                total += n;
                if (total > 1_000_000) throw new IOException("answer too large");
                buf.write(chunk, 0, n);
            }
            return buf.toString("UTF-8");
        }
    }
}
