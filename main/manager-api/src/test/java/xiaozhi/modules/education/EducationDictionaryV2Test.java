package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;

class EducationDictionaryV2Test {
    EducationDictionaryV2Test()throws Exception{}
    final ObjectMapper json=new ObjectMapper();
    final EducationCatalog catalog=new EducationCatalog(json){@Override com.fasterxml.jackson.databind.JsonNode onlineEnglish(String q){return null;}};
    @Test void wordPinyinAlignsEachCharacterAndDoesNotTruncateSixteenGlyphs(){
        var bank=catalog.dictionary("银行");
        var glyphs=(List<Map<String,Object>>)bank.get("characters");
        assertEquals(List.of("háng"),glyphs.get(1).get("pinyin"));
        assertEquals(List.of("chóng"),((List<Map<String,Object>>)catalog.dictionary("重庆").get("characters")).getFirst().get("pinyin"));
        assertEquals(16,((List<?>)catalog.dictionary("明".repeat(16)).get("characters")).size());
        assertThrows(RuntimeException.class,()->catalog.dictionary("明".repeat(17)));
        assertFalse((Boolean)((List<Map<String,Object>>)catalog.dictionary("龘").get("characters")).getFirst().get("strokeAvailable"));
    }
    @Test void pinyinShowsTheSelectedToneAndNeverSilentlySubstitutesAudio()throws Exception{
        var ming=EducationPinyin.describe("míng");
        assertEquals("m",ming.get("initial"));assertEquals("ing",ming.get("final"));assertEquals(2,ming.get("tone"));assertEquals("ming2",ming.get("key"));
        assertEquals("whole",EducationPinyin.describe("zhī").get("kind"));
        assertEquals("lv4",EducationPinyin.describe("lǜ").get("key"));
        assertEquals("ü",EducationPinyin.describe("jū").get("final"));
        assertEquals("üan",EducationPinyin.describe("quán").get("final"));
        assertEquals("ün",EducationPinyin.describe("jūn").get("final"));
        assertEquals("ju1",EducationPinyin.describe("jū").get("key"));
        var audio=new EducationPinyinAudio();
        assertEquals(true,audio.describe("ming2").get("available"));
        assertEquals(false,audio.describe("notasound5").get("available"));
        assertThrows(RuntimeException.class,()->audio.describe("../ming2"));
        var cue=(Map<?,?>)audio.describe("ming2").get("cue");assertEquals("zh-CN",cue.get("locale"));
    }
    @Test void everyPreparedWordHasRealAudioImageAndAnExplicitTeachingNote()throws Exception{
        for(String word:List.of("banana","window","evidence","apple","ship","cake")){
            var entry=catalog.dictionaryForDevice(word);
            assertEquals(true,entry.get("phonicsAvailable"),word);
            assertEquals(true,entry.get("wordAudioAvailable"),word);
            var card=EducationCards.word(entry,json,0,"phonics");
            assertEquals(6272,Base64.getDecoder().decode(card.get("illustrationData").toString()).length);
            assertEquals("english",card.get("visualKind"));
            assertFalse(entry.get("teachingNote").toString().isBlank());
        }
        assertEquals(false,catalog.dictionaryForDevice("astronomy").get("phonicsAvailable"));
        assertEquals(List.of(List.of(0),List.of(1,3),List.of(2)),catalog.dictionary("cake").get("graphemePositions"));
        assertEquals(false,new EducationAudio("/missing").describe("word","xyzzzzzzzzq",false).get("available"));
    }
    @Test void lexicalInputIsSeparateFromAcousticHintsAndStillRejectsPaths(){
        for(String word:List.of("can't","mother-in-law","ice cream","internationalization"))assertTrue(EducationWords.valid(word),word);
        for(String word:List.of("../cat","cat;start","-cat","cat--dog","x".repeat(33),"cat  / dog"))assertFalse(EducationWords.valid(word),word);
        assertEquals(List.of("I","C","E","空格","C","R","E","A","M"),EducationWords.spelling("ice cream"));
        assertEquals(new EnglishSpeech.Query("can't",null),EnglishSpeech.resolve("我想查单词can't"));
        assertEquals(new EnglishSpeech.Query("mother-in-law","spell"),EnglishSpeech.resolve("把mother-in-law拼写一遍"));
        assertEquals(new EnglishSpeech.MeaningQuery("香蕉","word",true),EnglishSpeech.meaningQuestion("请用英语读香蕉"));
        assertEquals(new EducationSpeech.Query("明",false,null),new EducationSpeech(catalog).resolve("教我写明字",null,false));
        assertEquals(new EducationSpeech.Query("明",false,null),new EducationSpeech(catalog).resolve("我想查明字怎么写",null,false));
        assertEquals(new EducationSpeech.Query("银行",false,null),new EducationSpeech(catalog).resolve("教我写银行",null,false));
    }
    @Test void currentCharacterCardUsesTheContextAndReportsMissingStrokesHonestly(){
        var card=EducationCards.word(catalog.dictionary("银行"),json,1,"pinyin");
        assertEquals("行",card.get("character"));assertEquals("háng",card.get("pinyin"));assertEquals(1,card.get("characterIndex"));
        assertEquals("pinyin",card.get("visualKind"));
        assertTrue(LearningIntents.action("nextCharacter","请看下一个字"));
        assertEquals(12,LearningIntents.index("characterNumber","看第十二个字"));
    }
    @Test void exactMeaningsAndVerifiedTeachingCoverageRemainSeparate(@TempDir java.nio.file.Path directory)throws Exception{
        var library=new DictionaryLibrary(json,directory,false);
        ReflectionTestUtils.setField(catalog,"dictionaryLibrary",library);
        var unknown=catalog.dictionary("明天星辰河水");
        assertEquals("PARTIAL",unknown.get("dictionaryStatus"));
        assertEquals(List.of(),unknown.get("dictionaryDefinitions"));
        assertTrue(unknown.get("dictionaryNotice").toString().contains("整词释义"));
        var exact=catalog.dictionary("不太");
        assertEquals("FOUND",exact.get("dictionaryStatus"));
        assertEquals("bú tài",exact.get("pinyin"));
        assertTrue(exact.get("meaningZh").toString().contains("程度"));
        var glyph=(Map<?,?>)((List<?>)catalog.dictionary("㕮").get("characters")).getFirst();
        assertEquals(List.of("fǔ"),glyph.get("pinyin"));
        assertEquals(7,glyph.get("strokeCount"));
        assertEquals(false,glyph.get("strokeAvailable"));
        for(String word:List.of("résumé","3D printer","COVID-19","generative AI")){
            var entry=catalog.dictionary(word);
            assertEquals("FOUND",entry.get("dictionaryStatus"),word);
            assertFalse(((List<?>)entry.get("dictionaryDefinitions")).isEmpty(),word);
            assertEquals("FULL",library.offlineState(entry.get("query").toString(),"en"),word);
            var index=new DictionaryDirectory(json,library,directory).browse("english",word,"","",0,1,20);
            assertEquals(1L,index.get("total"),word);
        }
        assertEquals("résumé",EducationWords.lookupKey("RE\u0301SUME\u0301"));
        assertFalse(EducationWords.lookupValid("../3d printer"));
        assertFalse(EducationWords.lookupValid("123"));
        assertFalse(EducationWords.valid("3d printer"));
        var shop=catalog.dictionary("shop");
        assertEquals(List.of(List.of(0,1),List.of(2),List.of(3)),shop.get("graphemePositions"));
        assertEquals(true,shop.get("phonicsAvailable"));
        var demo=new EducationAudio("/missing").describe("phonics","shop");
        assertEquals(true,demo.get("available"));
        assertEquals(4,((List<?>)((Map<?,?>)demo.get("cue")).get("steps")).size());
    }
    @Test void commonSchoolReadingsKeepContextAndUseTheCorrectRecording(@TempDir java.nio.file.Path directory)throws Exception{
        ReflectionTestUtils.setField(catalog,"dictionaryLibrary",new DictionaryLibrary(json,directory,false));
        var foot=catalog.dictionary("足");
        assertEquals("zú",foot.get("pinyin"));
        assertTrue(((List<?>)foot.get("readings")).contains("jù"));
        assertEquals("xū",catalog.dictionary("戌").get("pinyin"));
        assertEquals("yǎng huà huán yuán",catalog.dictionary("氧化还原").get("pinyin"));
        var erhua=(List<Map<String,Object>>)catalog.dictionary("一会儿").get("characters");
        assertEquals("r",erhua.getLast().get("contextPinyin"));
        assertEquals("是的",new EducationPinyinAudio().describe("de5").get("example"));
        assertEquals(new EducationPinyinAudio().describe("jv4").get("data"),new EducationPinyinAudio().describe("ju4").get("data"));
        assertEquals("FOUND",catalog.dictionary("秋风").get("dictionaryStatus"));
        assertEquals("FOUND",catalog.dictionary("三角函数").get("dictionaryStatus"));
    }
    @Test void timeAbbreviationsAndAlternateEnglishReadingsHavePlayableWav(@TempDir java.nio.file.Path directory)throws Exception{
        ReflectionTestUtils.setField(catalog,"dictionaryLibrary",new DictionaryLibrary(json,directory,false));
        var audio=new EducationAudio("/missing");
        for(String word:List.of("Ａ．Ｍ．","p.m","a.m.","p.m.")){
            var entry=catalog.dictionary(word);
            assertEquals("FOUND",entry.get("dictionaryStatus"),word);
            assertEquals(true,entry.get("wordAudioAvailable"));
            assertEquals(false,entry.get("spellAudioAvailable"));
            assertEquals(true,audio.describe("word",word).get("available"),word);
        }
        assertFalse(EducationWords.lookupValid("x.y."));
        assertEquals(2,((List<?>)catalog.dictionary("read").get("wordPronunciations")).size());
        assertNotEquals(audio.describeVariant("read","present").get("data"),audio.describeVariant("read","past").get("data"));
        assertEquals(true,catalog.dictionary("sheep").get("phonicsAvailable"));
    }
}
