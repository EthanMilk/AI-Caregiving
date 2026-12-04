package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.zip.GZIPInputStream;
import org.springframework.core.io.ClassPathResource;

/** The English definitions and the A–Z directory are available inside the application JAR. */
final class OpenEnglishWordnet {
    static final String NAME = "Open English Wordnet / Princeton WordNet";
    static final String URL = "https://en-word.net/downloads";
    static final String LICENSE = "CC BY 4.0 · Princeton WordNet License";
    private final ObjectMapper json;
    private final JsonNode manifest;
    private final Map<String, JsonNode> shards = new LinkedHashMap<>(8, .75f, true);

    OpenEnglishWordnet(ObjectMapper json) {
        this.json = json;
        try (var input = new ClassPathResource("education/wordnet/manifest.json").getInputStream()) {
            manifest = json.readTree(input);
        } catch (IOException failure) {
            throw new UncheckedIOException("Missing bundled Open English Wordnet manifest", failure);
        }
    }

    JsonNode entry(String key, int bucket) {
        return shard(String.format(Locale.ROOT, "entries-%02d", bucket % 64)).path(key);
    }

    JsonNode index(String initial) {
        return shard("index-" + initial.toLowerCase(Locale.ROOT));
    }

    boolean contains(String key) {
        if (key.isEmpty() || key.charAt(0) < 'a' || key.charAt(0) > 'z') return false;
        var words = index(key.substring(0, 1));
        int lo = 0, hi = words.size() - 1;
        while (lo <= hi) {
            int middle = (lo + hi) >>> 1;
            int comparison = words.get(middle).asText().compareTo(key);
            if (comparison == 0) return true;
            if (comparison < 0) lo = middle + 1;
            else hi = middle - 1;
        }
        return false;
    }

    int count(String initial) {
        return manifest.path("initials").path(initial.toLowerCase(Locale.ROOT)).asInt();
    }

    int size() {
        return manifest.path("entries").asInt();
    }

    private synchronized JsonNode shard(String name) {
        var cached = shards.get(name);
        if (cached != null) return cached;
        var file = new ClassPathResource("education/wordnet/" + name + ".json.gz");
        try (var input = file.getInputStream(); var compressed = new GZIPInputStream(input)) {
            var value = json.readTree(compressed);
            shards.put(name, value);
            if (shards.size() > 3) shards.remove(shards.keySet().iterator().next());
            return value;
        } catch (IOException failure) {
            throw new UncheckedIOException("Could not read bundled Open English Wordnet shard " + name, failure);
        }
    }
}
