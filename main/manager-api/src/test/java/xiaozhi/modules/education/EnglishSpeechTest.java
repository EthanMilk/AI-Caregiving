package xiaozhi.modules.education;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EnglishSpeechTest {
    @Test void acousticWordShapesUseFullDictionaryBoundsWithoutAcceptingSentences(){
        for(String word:List.of("internationalization","mother-in-law","can't","a".repeat(32))){
            assertTrue(EducationWords.single(word),word);
            assertTrue(EnglishSpeech.ambiguousShortWord(word),word);
            assertTrue(EnglishSpeech.ambiguousShortWord(word+"猫"),word);
            assertEquals(new EnglishSpeech.Query(word,"spell"),EnglishSpeech.resolve(word+"怎么拼写"));
        }
        for(String word:List.of("a".repeat(33),"cat--dog","-cat","cat-","cat/dog","cat dog"))
            assertFalse(EducationWords.single(word),word);
        assertFalse(EnglishSpeech.ambiguousShortWord("a".repeat(33)));
    }
    @Test void uncertainEnglishGateCoversLongWordsAndMixedDecoderArtifactsWithoutCatchingHardware(){
        for(String value:List.of("airlephone","banana","win度"))assertTrue(EnglishSpeech.ambiguousShortWord(value),value);
        for(String value:List.of("A股","B超","待机","音量","听拼读","hello"))assertFalse(EnglishSpeech.ambiguousShortWord(value),value);
    }
    @Test void chineseMeaningQuestionsKeepTheRequestedEnglishTeachingMode(){
        assertEquals(new EnglishSpeech.MeaningQuery("狗","spell",true),EnglishSpeech.meaningQuestion("狗的英语怎么写？"));
        assertEquals(new EnglishSpeech.MeaningQuery("狗","spell",true),EnglishSpeech.meaningQuestion("狗的狗的英英语怎么写？"));
        assertEquals(new EnglishSpeech.MeaningQuery("猫","word",true),EnglishSpeech.meaningQuestion("请帮我猫的英文怎么读？"));
        assertEquals(new EnglishSpeech.MeaningQuery("书","word",true),EnglishSpeech.meaningQuestion("书的单词怎么说？"));
        assertEquals(new EnglishSpeech.MeaningQuery("狗","spell",true),EnglishSpeech.meaningQuestion("不是是狗的单词怎么拼写？"));
        assertEquals(new EnglishSpeech.MeaningQuery("猫","spell",true),EnglishSpeech.meaningQuestion("猫的英语单词怎么写？"));
        assertEquals(new EnglishSpeech.MeaningQuery("狗","word",true),EnglishSpeech.meaningQuestion("狗用英语怎么说呢？"));
        for(String text:List.of("狗狗怎么拼读？","狗狗怎么拼毒？"))
            assertEquals(new EnglishSpeech.MeaningQuery("狗","phonics",false),EnglishSpeech.meaningQuestion(text),text);
    }
    @Test void languageFirstMeaningQuestionsPreserveTheObjectAndAudioMode(){
        assertEquals(new EnglishSpeech.MeaningQuery("苹果","word",true),EnglishSpeech.meaningQuestion("英语单词，苹果，怎么说？"));
        assertEquals(new EnglishSpeech.MeaningQuery("苹果","spell",true),EnglishSpeech.meaningQuestion("请帮我英文单词苹果如何拼写？"));
        assertEquals(new EnglishSpeech.MeaningQuery("猫","phonics",true),EnglishSpeech.meaningQuestion("英语猫怎么拼读呢？"));
        for(String text:List.of("不要英语单词苹果怎么说","我不想英语单词苹果怎么读","英语单词苹果怎么说然后关机","英语课今天讲什么","“英语单词苹果怎么说”是什么意思"))
            assertNull(EnglishSpeech.meaningQuestion(text),text);
    }
    @Test void meaningQueriesDoNotRewriteChineseWritingOrUnrelatedConversation(){
        for(String text:List.of("红字怎么写？","狗字怎么拼读？","猫的狗的英语怎么写？","不要狗的英语怎么写","不是狗的英语怎么写","我家的狗怎么了","狗的音量怎么调高","cat猫怎么拼写","这个单词怎么拼写","这个词怎么拼读","它怎么读"))
            assertNull(EnglishSpeech.meaningQuestion(text),text);
    }
    @Test void contextualDiagramQuestionsAreControlsRatherThanNewAcousticWords(){
        for(String text:List.of("有图示吗？","有没有图？","图示")){
            assertEquals("overview",EnglishSpeech.diagramKind(text));assertFalse(EnglishSpeech.ambiguousShortWord(text));
        }
        assertEquals("phonics",EnglishSpeech.diagramKind("显示拼读图"));
        assertEquals("spell",EnglishSpeech.diagramKind("请给我看拼写图"));
        assertEquals("steps",EnglishSpeech.diagramKind("看笔顺图"));
        assertNull(EnglishSpeech.diagramKind("图书馆怎么走"));assertNull(EnglishSpeech.diagramKind("不要显示拼写图"));
    }
    @Test void mixedNaturalQuestionsKeepTheWordAndRequestedTeachingMode(){
        assertEquals(new EnglishSpeech.Query("cat","spell"),EnglishSpeech.resolve("cat猫单词怎么拼写？"));
        assertEquals(new EnglishSpeech.Query("ship","phonics"),EnglishSpeech.resolve("帮我把ship这个英文单词拼读一下"));
        assertEquals(new EnglishSpeech.Query("cat","word"),EnglishSpeech.resolve("cat怎么读？"));
        assertEquals(new EnglishSpeech.Query("a","word"),EnglishSpeech.resolve("英文字母A怎么读"));
        for(String text:List.of("查完单词，banana。","查一个单词 banana","查个英文单词banana"))
            assertEquals(new EnglishSpeech.Query("banana",null),EnglishSpeech.resolve(text),text);
    }
    @Test void chatHardwareNegationsAndMultipleWordsDoNotBecomeDictionaryRequests(){
        for(String text:List.of("我家的cat把杯子打翻了，怎么办？","cat的发音很有意思","不要查单词cat","请不要听cat的拼读","cat和dog怎么拼写","cat音量调高","cat","他说查单词banana，但是我想先聊天。","谁就变成组，这也是为什么现在那么多人把凯购的原因。因为这个模式推查单词banana折国英雄联的设计事业阻卖给玩家为实力无伤法律。"))
            assertNull(EnglishSpeech.resolve(text),text);
    }
    @Test void balancedDecoderQuotesDoNotHideACompleteWordOrExtractUnrelatedQuotedSpeech(){
        for(String text:List.of("查单词“banana”。","查单词‘banana’。","查单词\"banana\"。","查单词'banana'。"))
            assertEquals(new EnglishSpeech.Query("banana",null),EnglishSpeech.resolve(text),text);
        for(String text:List.of("他说查单词“cat”，但我想聊天","查单词“cat / dog”","查单词“cat\"。"))
            assertNull(EnglishSpeech.resolve(text),text);
    }
    @Test void acknowledgementsAndControlsAreNotUnresolvedEnglishWords(){
        assertTrue(EnglishSpeech.ambiguousShortWord("看"));
        assertTrue(EnglishSpeech.ambiguousShortWord("Sp"));
        for(String word:List.of("是的","不是","好的","停一下","待机","关机","继续","音量","hi","OK","yes","我今天很开心"))
            assertFalse(EnglishSpeech.ambiguousShortWord(word),word);
    }
    @Test void lowVocabularyScoresRemainRejectedInsteadOfBecomingCertainEnglishWords(){
        assertTrue(EnglishSpeech.validCandidateConfidence(Map.of("confidence",.92,"scope","short")));
        assertFalse(EnglishSpeech.validCandidateConfidence(Map.of("confidence",.577,"scope","short")));
        assertFalse(EnglishSpeech.validCandidateConfidence(Map.of("confidence",Double.NaN,"scope","short")));
    }
    @Test void weakIndependentAgreementCanOnlyOfferAConfirmationNeverAnAutomaticLookup(){
        var candidate=Map.of("word","dog","confidence",.3763,"requiresConfirmation",true,"verification",Map.of("engine","qwen3_asr","word","dog"));
        assertTrue(EnglishSpeech.validCandidateConfidence(candidate));assertFalse(EnglishSpeech.automaticLookupAllowed(candidate));
        assertFalse(EnglishSpeech.validCandidateConfidence(Map.of("word","dog","confidence",.3763,"verification",Map.of("engine","qwen3_asr","word","dog"))));
        assertFalse(EnglishSpeech.validCandidateConfidence(Map.of("word","dog","confidence",.3763,"requiresConfirmation",true)));
    }
    @Test void contextualAudioInstructionsAndNaturalConfirmationsStayDistinct(){
        assertEquals("phonics",EnglishSpeech.audioKind("请再拼读一遍吧"));
        assertEquals("phonics",EnglishSpeech.audioKind("听听读"));
        assertEquals("word",EnglishSpeech.audioKind("它怎么读"));
        assertEquals("spell",EnglishSpeech.audioKind("这个单词怎么拼写"));
        assertNull(EnglishSpeech.audioKind("不要听拼读"));
        for(String text:List.of("听拼读","听听读","听拼写","嗯，对的"))assertFalse(EnglishSpeech.ambiguousShortWord(text),text);
        for(String text:List.of("是的，就是这个","嗯，对的","对，就是cat"))assertTrue(EnglishSpeech.confirms(text,"cat"),text);
        for(String text:List.of("不是这个","是的，不是这个","对，就是dog"))assertFalse(EnglishSpeech.confirms(text,"cat"),text);
    }
}
