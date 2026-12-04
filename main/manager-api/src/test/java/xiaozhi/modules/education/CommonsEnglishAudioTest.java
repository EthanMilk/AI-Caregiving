package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.URI;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import static org.junit.jupiter.api.Assertions.*;

class CommonsEnglishAudioTest {
    private final ObjectMapper json = new ObjectMapper();

    @Test void explicitPlaybackUsesExactRegionalFileChecksHashAndCachesOnlyVerifiedAudio() throws Exception {
        byte[] ogg = new byte[64];
        System.arraycopy(new byte[]{'O','g','g','S'}, 0, ogg, 0, 4);
        String sha1 = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-1").digest(ogg));
        var info = Map.of("size",ogg.length, "duration",1.25, "mediatype","AUDIO", "sha1",sha1,
            "descriptionurl","https://commons.wikimedia.org/wiki/File:En-us-gravity.ogg",
            "url","https://upload.wikimedia.org/wikipedia/commons/7/7e/En-us-gravity.ogg",
            "extmetadata",Map.of("Artist",Map.of("value","<b>Example Speaker</b>"),
                "LicenseShortName",Map.of("value","CC BY-SA 3.0"),
                "LicenseUrl",Map.of("value","https://creativecommons.org/licenses/by-sa/3.0/")));
        var metadata = json.writeValueAsBytes(Map.of("query", Map.of("pages", Map.of("12",
            Map.of("title","File:En-us-gravity.ogg","imageinfo",Arrays.asList(info))))));
        var calls = new AtomicInteger();
        var source = new CommonsEnglishAudio(json,true){
            @Override byte[] get(URI uri,long deadline){
                calls.incrementAndGet();
                return uri.getHost().equals("commons.wikimedia.org") ? metadata : ogg;
            }
        };
        var playback = source.lookup("gravity");
        assertEquals("audio/ogg",playback.get("mime"));
        assertEquals("en-US",((Map<?,?>)playback.get("cue")).get("locale"));
        assertEquals("Example Speaker",((EducationAudio.Recording)playback.get("recording")).artist());
        assertEquals(playback,source.lookup("gravity"));assertEquals(2,calls.get());
        assertNull(source.lookup("not-gravity"));assertEquals(3,calls.get());
        assertNull(source.lookup("../gravity"));assertEquals(3,calls.get());
        var corrupt = new CommonsEnglishAudio(json,true) {
            @Override byte[] get(URI uri,long deadline){
                return uri.getHost().equals("commons.wikimedia.org") ? metadata : new byte[64];
            }
        };
        assertNull(corrupt.lookup("gravity"));
        assertNull(new CommonsEnglishAudio(json,false).lookup("gravity"));
    }

    @Test @EnabledIfSystemProperty(named="dictionary.audio.live",matches="true")
    void actualCommonsRecordingOutsideTheBundledLessonsDecodesAndReturnsCredits() {
        var playback = new CommonsEnglishAudio(json,true).lookup("gravity");
        assertNotNull(playback);
        var recording = (EducationAudio.Recording)playback.get("recording");
        assertEquals("en-US",recording.locale());
        assertEquals("audio/ogg",playback.get("mime"));
        assertTrue(playback.get("data").toString().length()>1024);
    }
}
