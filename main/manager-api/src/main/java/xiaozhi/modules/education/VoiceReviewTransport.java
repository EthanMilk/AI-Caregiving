package xiaozhi.modules.education;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicLong;

final class VoiceReviewTransport {
    private static final AtomicLong next = new AtomicLong();

    static boolean reserve() {
        long now = System.currentTimeMillis();
        long previous = next.get();
        return now >= previous && next.compareAndSet(previous, now + 20_000);
    }

    static void open(HttpClient http, String base) {
        if (base == null || base.isBlank()) return;
        URI review = URI.create(base);
        if (!"https".equalsIgnoreCase(review.getScheme()) || review.getHost() == null
                || review.getUserInfo() != null || review.getRawQuery() != null || review.getFragment() != null) return;
        String path = base.replaceFirst("/+$", "");
        if (!path.endsWith("/chat/completions")) path += "/chat/completions";
        var request = HttpRequest.newBuilder(URI.create(path)).timeout(Duration.ofSeconds(2))
                .method("HEAD", HttpRequest.BodyPublishers.noBody()).build();
        http.sendAsync(request, HttpResponse.BodyHandlers.discarding());
    }
}
