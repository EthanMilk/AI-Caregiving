package xiaozhi.modules.education;

import java.io.*;
import javax.sound.sampled.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EducationAudioTest {
    final EducationAudio audio=new EducationAudio();
    @Test void aTemporarySynthesizerFailureIsRetryableInsteadOfAnInternalServerError()throws Exception{
        var failing=new EducationAudio("/unused"){
            @Override public boolean dynamicAvailable(){return true;}
            @Override public byte[] read(String kind,String word)throws Exception{throw new IOException("ENGLISH_SYNTHESIS_FAILED");}
        };
        var result=failing.describe("word","computer",true);
        assertEquals(false,result.get("available"));assertEquals("RETRYABLE_ERROR",result.get("status"));
        assertFalse(result.containsKey("data"));
    }
    @Test void uncuratedWordStillSpellsAllLettersAsValidBoundedPcm()throws Exception{
        byte[] raw=audio.read("spell","window");
        try(var sound=AudioSystem.getAudioInputStream(new ByteArrayInputStream(raw))){
            assertEquals(1,sound.getFormat().getChannels());assertEquals(16,sound.getFormat().getSampleSizeInBits());
            double duration=sound.getFrameLength()/sound.getFormat().getSampleRate();assertTrue(duration>2&&duration<10);
        }
        assertTrue(raw.length<1048576);
    }
    @Test void missingPhonicsIsNotReplacedWithSpellingAndPathsAreRejected(){
        assertThrows(RuntimeException.class,()->audio.read("phonics","astronomy"));
        assertThrows(RuntimeException.class,()->audio.read("spell","../secret"));
    }
    @Test void preparedTimelineMatchesRealSpellingAndPhonicsAudio()throws Exception{
        for(String kind:java.util.List.of("spell","phonics")){
            var demo=audio.describe(kind,"ship");var cue=(java.util.Map<?,?>)demo.get("cue");
            var steps=(java.util.List<java.util.Map<String,Object>>)cue.get("steps");
            assertEquals("ship",cue.get("word"));assertEquals("en-GB",cue.get("locale"));
            assertEquals(0,steps.getFirst().get("startMs"));
            assertEquals(cue.get("durationMs"),steps.getLast().get("endMs"));
            assertEquals("blend",steps.getLast().get("phase"));
        }
        var dynamic=(java.util.Map<?,?>)audio.describe("spell","banana").get("cue");
        var spelling=(java.util.List<java.util.Map<String,Object>>)dynamic.get("steps");
        assertEquals(dynamic.get("durationMs"),spelling.getLast().get("endMs"));
    }
    @Test void wholeWordUsesTheCreditedRecordingAndItsActualDurationEvenWithoutASynthesizer() throws Exception {
        var local=new EducationAudio("/absent-english-engine");
        var apple=local.describe("word","Apple",true);
        assertEquals("READY",apple.get("status"));
        var cue=(java.util.Map<?,?>)apple.get("cue");
        var source=(EducationAudio.Recording)cue.get("recording");
        assertEquals("en-GB",cue.get("locale"));
        assertTrue(source.artist().contains("Judith Franck"));
        assertTrue(source.url().endsWith("File:En-uk-apple.ogg"));
        byte[] wav=java.util.Base64.getDecoder().decode(apple.get("data").toString());
        try(var clip=AudioSystem.getAudioInputStream(new ByteArrayInputStream(wav))){
            assertEquals(1,clip.getFormat().getChannels());
            assertEquals(Math.round(1000*clip.getFrameLength()/clip.getFormat().getFrameRate()),cue.get("durationMs"));
        }
        assertArrayEquals(local.read("word","apple"),wav);
        assertEquals("UNAVAILABLE",local.describe("word","astrophotometer",true).get("status"));
        assertFalse(((java.util.Map<?,?>)local.describe("word","a").get("cue")).containsKey("recording"));
    }
    @Test void optionalLocalEngineProvidesUncuratedWordAndBoundedCachedAudio()throws Exception{
        if(System.getenv("EDUCATION_ESPEAK")==null){
            var unavailable=new EducationAudio("/missing-english-engine");
            assertFalse(unavailable.dynamicAvailable());
            assertThrows(RuntimeException.class,()->unavailable.read("word","astrophotometer"));
            return;
        }
        var english=new EducationAudio(System.getenv("EDUCATION_ESPEAK"));
        assertTrue(english.dynamicAvailable(),"Local English engine must be supplied for deployment checks");
        byte[] banana=english.read("word","banana");assertTrue(banana.length>1000&&banana.length<=1048576);
        assertArrayEquals(banana,english.read("word","banana"));
        assertEquals(english.recording("banana")==null?"en-GB":english.recording("banana").locale(),
            ((java.util.Map<?,?>)english.describe("word","banana").get("cue")).get("locale"));
        assertThrows(RuntimeException.class,()->english.read("word","banana;start"));
        assertThrows(RuntimeException.class,()->english.read("phonics","astronomy"));
    }
}
