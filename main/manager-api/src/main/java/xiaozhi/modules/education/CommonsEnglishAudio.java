package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import org.jsoup.Jsoup;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** A user-initiated web playback request can look up an exact regional recording on Commons. */
@Component
class CommonsEnglishAudio {
    private static final String COMMONS = "commons.wikimedia.org";
    private static final int MAX_CLIP_BYTES = 512 * 1024;
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();
    private final Semaphore workers = new Semaphore(3);
    private final Map<String, Cached> cache = new LinkedHashMap<>(48, .75f, true);
    private final ObjectMapper json;
    private final boolean online;

    private record Cached(long expires, Map<String,Object> result) {}
    private record Candidate(URI media, EducationAudio.Recording credit, int durationMs, int bytes) {}

    CommonsEnglishAudio(ObjectMapper json, @Value("${education.dictionary.online:true}") boolean online) {
        this.json = json;
        this.online = online;
    }

    boolean supports(String word) {
        return online && EducationWords.valid(word) && word.length() > 1;
    }

    Map<String,Object> lookup(String word) {
        if (!supports(word)) return null;
        synchronized (cache) {
            var cached = cache.get(word);
            if (cached != null && cached.expires() > System.nanoTime()) return cached.result();
        }
        if (!workers.tryAcquire()) return null;
        try {
            long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(9);
            String titles = "File:En-uk-" + word + ".ogg|File:En-us-" + word + ".ogg";
            URI query = URI.create("https://" + COMMONS + "/w/api.php?action=query&format=json&prop=imageinfo"
                + "&iiprop=url%7Csha1%7Csize%7Cmediatype%7Cextmetadata"
                + "&iiextmetadatafilter=LicenseShortName%7CLicenseUrl%7CArtist%7CImageDescription%7CRestrictions&titles="
                + URLEncoder.encode(titles, StandardCharsets.UTF_8));
            var pages = json.readTree(get(query, deadline)).path("query").path("pages");
            Candidate clip = null;
            for (var page : pages) {
                var candidate = candidate(word, page);
                if (candidate != null && (clip == null || candidate.credit().locale().equals("en-GB"))) clip = candidate;
            }
            if (clip == null) {
                if (pages.isObject() && !pages.isEmpty()) remember(word, null, Duration.ofHours(4));
                return null;
            }
            byte[] bytes = get(clip.media(), deadline);
            if (bytes.length != clip.bytes() || bytes.length < 32 || bytes[0] != 'O' || bytes[1] != 'g'
                || bytes[2] != 'g' || bytes[3] != 'S'
                || !HexFormat.of().formatHex(MessageDigest.getInstance("SHA-1").digest(bytes)).equals(clip.credit().sourceSha1()))
                return null;
            var cue = Map.of("kind","word","word",word,"locale",clip.credit().locale(),"durationMs",clip.durationMs(),
                "steps",List.of(Map.of("phase","blend","index",0,"startMs",0,"endMs",clip.durationMs())));
            Map<String,Object> result = Map.of("available",true,"status","READY","mime","audio/ogg",
                "data",Base64.getEncoder().encodeToString(bytes),"cue",cue,"recording",clip.credit(),
                "wordAudioLabel",clip.credit().label());
            remember(word, result, Duration.ofDays(1));
            return result;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return null;
        } catch (Exception unavailable) {
            return null;
        } finally {
            workers.release();
        }
    }

    private void remember(String word, Map<String,Object> result, Duration ttl) {
        synchronized (cache) {
            cache.put(word, new Cached(System.nanoTime() + ttl.toNanos(), result));
            while (cache.size() > 32) cache.remove(cache.keySet().iterator().next());
        }
    }

    byte[] get(URI uri, long deadline) throws Exception {
        long remaining = deadline - System.nanoTime();
        if (remaining <= 0) throw new IOException("Commons audio lookup timed out");
        var request = HttpRequest.newBuilder(uri).timeout(Duration.ofNanos(remaining))
            .header("User-Agent", "XiaozhiDictionary/1.0 (+https://github.com/xinnan-tech/xiaozhi-esp32-server)").build();
        var pending = http.sendAsync(request, response -> new DictionaryLibrary.LimitedBody());
        try {
            var response = pending.get(remaining, TimeUnit.NANOSECONDS);
            if (response.statusCode() != 200) throw new IOException("Commons recording unavailable");
            return response.body();
        } finally {
            if (!pending.isDone()) pending.cancel(true);
        }
    }

    private static Candidate candidate(String word, JsonNode page) {
        String title = page.path("title").asText();
        String locale;
        if (title.equals("File:En-uk-" + word + ".ogg")) locale = "en-GB";
        else if (title.equals("File:En-us-" + word + ".ogg")) locale = "en-US";
        else return null;
        var info = page.path("imageinfo").path(0);
        var meta = info.path("extmetadata");
        int bytes = info.path("size").asInt();
        int duration = (int)Math.round(info.path("duration").asDouble() * 1000);
        String author = Jsoup.parse(meta.path("Artist").path("value").asText()).text();
        String description = Jsoup.parse(meta.path("ImageDescription").path("value").asText()).text().toLowerCase(Locale.ROOT);
        String license = meta.path("LicenseShortName").path("value").asText();
        String licenseUrl = meta.path("LicenseUrl").path("value").asText().replaceFirst("^http:", "https:");
        String hash = info.path("sha1").asText();
        if (!info.path("mediatype").asText().equals("AUDIO") || bytes <= 0 || bytes > MAX_CLIP_BYTES
            || duration < 100 || duration > 10000 || author.isBlank() || !hash.matches("[a-f0-9]{40}")
            || description.matches("(?s).*(synthe[st]|text[- ]to[- ]speech|computer.generated).*")
            || !meta.path("Restrictions").path("value").asText().isBlank()
            || !license.matches("CC BY(-SA)? [0-9].*|CC0|Public domain")
            || !licenseUrl.startsWith("https://creativecommons.org/")) return null;
        String source = info.path("descriptionurl").asText();
        URI media = URI.create(info.path("url").asText());
        if (!source.startsWith("https://commons.wikimedia.org/wiki/File:")
            || !"https".equals(media.getScheme()) || !"upload.wikimedia.org".equals(media.getRawAuthority())
            || !media.getPath().startsWith("/wikipedia/commons/") || !media.getPath().endsWith(".ogg")) return null;
        return new Candidate(media, new EducationAudio.Recording(locale,author,source,license,licenseUrl,hash),duration,bytes);
    }
}
