package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.util.*;
import org.junit.jupiter.api.*;
import static org.junit.jupiter.api.Assertions.*;

class EducationCatalogTest {
    static ObjectMapper json=new ObjectMapper();
    static EducationCatalog catalog;
    @BeforeAll static void load()throws Exception{catalog=new EducationCatalog(json){@Override JsonNode onlineEnglish(String q){return null;}};}
    @Test void offlineStrokeDataIncludesRealTrajectoriesAndContextualPinyin(){
        var value=catalog.dictionary("明");var chars=(List<Map<String,Object>>)value.get("characters");
        assertEquals(8,((JsonNode)chars.getFirst().get("strokes")).size());
        assertTrue(value.get("pinyin").toString().contains("míng"));
        assertEquals("chóng qìng",catalog.dictionary("重庆").get("pinyin"));
    }
    @Test void phonicsAndSpellingAreDifferentAndUnknownSegmentsAreNotGuessed(){
        var ship=catalog.dictionary("ship");assertEquals(List.of("S","H","I","P"),ship.get("letters"));
        assertEquals(3,((JsonNode)ship.get("graphemes")).size());assertEquals(true,ship.get("phonicsAvailable"));
        assertEquals(false,catalog.dictionary("astronomy").get("phonicsAvailable"));
    }
    @Test void allSchoolStagesHaveUsableLessonsAndBooks(){for(int grade=1;grade<=12;grade++){assertFalse(catalog.lessons(grade).isEmpty());assertFalse(catalog.books(grade,"").isEmpty());}}
    @Test void simpleHelpRetainsTheCurrentProblemsConditionsInsteadOfSubstitutingAnotherExample(){
        String perimeter=catalog.lesson("unit-3-math-2").path("steps").get(0).path("simple").asText();
        assertTrue(perimeter.contains("长5厘米、宽3厘米"));assertFalse(perimeter.contains("边长4厘米"));
        String triangle=catalog.lesson("unit-8-math-2").path("steps").get(0).path("simple").asText();
        assertTrue(triangle.contains("直角边长为3和4"));assertFalse(triangle.contains("直角边6和8"));
    }
    @Test void preschoolProvidesShortSpokenActivitiesWithoutBorrowingSchoolCurriculum(){
        var lessons=catalog.lessons(0);assertEquals(4,lessons.size());
        assertEquals(Set.of("数学","语文","英语"),lessons.stream().map(l->l.get("subject")).collect(java.util.stream.Collectors.toSet()));
        for(var lesson:lessons){
            String id=lesson.get("id").toString();assertTrue(id.startsWith("preschool-"));
            catalog.suitable(id,0);assertThrows(RuntimeException.class,()->catalog.suitable(id,3));
            assertEquals(3,lesson.get("minutes"));
            for(var step:catalog.lesson(id).path("steps")){
                assertFalse(step.path("question").asText().isBlank());
                assertFalse(step.path("accepted").isEmpty());
                assertEquals(100,EducationService.ruleScore(step,step.path("accepted").get(0).asText()));
            }
        }
        assertThrows(RuntimeException.class,()->catalog.suitable("graded-3-math",0));
        var books=catalog.books(0,"");assertEquals(1,books.size());assertEquals(true,books.getFirst().get("readable"));
        assertFalse(catalog.book("preschool-umbrella").path("paragraphs").isEmpty());
    }
    @Test void detachedOpenQuestionIncludesItsKnowledgeWithoutMutatingTheLesson(){
        var steps=catalog.lesson("graded-3-math").path("steps");
        var snapshot=EducationCatalog.contextualStep(steps,1);
        assertEquals(steps.get(0).path("text").asText(),snapshot.path("contextText").asText());
        assertTrue(EducationCatalog.learningText(snapshot).startsWith(steps.get(0).path("text").asText()+"\n"));
        assertFalse(steps.get(1).has("contextText"));
        assertEquals(steps.get(1).path("text"),snapshot.path("text"));
    }
    @Test void eachGradeHasThreeDedicatedLessonsAndValidatedQuestions(){
        var ids=new HashSet<String>();
        for(int grade=1;grade<=12;grade++){
            int year=grade;var list=catalog.lessons(grade).stream().filter(l->l.get("id").toString().startsWith("graded-")).toList();
            assertEquals(3,list.size());
            for(var l:list){String id=l.get("id").toString();assertTrue(ids.add(id));var value=catalog.lesson(id);assertEquals(year,value.path("minGrade").asInt());assertEquals(year,value.path("maxGrade").asInt());
                for(var step:value.path("steps")){assertFalse(step.path("question").asText().isBlank());assertFalse(step.path("text").asText().isBlank());}
                assertFalse(value.path("steps").get(0).path("accepted").isEmpty());
            }
        }
        assertEquals(36,ids.size());
    }
    @Test void unsafeAudioAndNonDictionaryInputAreRejected(){
        assertEquals("mother-in-law",catalog.dictionary("mother-in-law").get("query"));
        assertEquals("can't",catalog.dictionary("can't").get("query"));
        assertThrows(RuntimeException.class,()->catalog.dictionary("../../etc"));
        assertFalse(EducationCatalog.allowedAudio("http://127.0.0.1/a.wav"));
        assertFalse(EducationCatalog.allowedAudio("https://upload.wikimedia.org.attacker.test/a.wav"));
        assertFalse(EducationCatalog.allowedAudio("https://upload.wikimedia.org:8080/a.wav"));
        assertTrue(EducationCatalog.allowedAudio("https://upload.wikimedia.org/a.wav"));
    }
    @Test void fullLocalPronunciationLexiconIsAvailableBeyondIllustratedWords(){
        for(String word:List.of("banana","rabbit","elephant","window","computer")){
            assertTrue(catalog.knownEnglishWord(word),word);
            assertFalse(((List<?>)catalog.dictionary(word).get("arpabet")).isEmpty(),word);
        }
        assertFalse(catalog.knownEnglishWord("xyzzzzzzzzq"));
    }
    @Test void devicePronunciationNeverWaitsForAnOptionalOnlineMeaning()throws Exception{
        var local=new EducationCatalog(json){@Override JsonNode onlineEnglish(String q){throw new AssertionError("device must stay local");}};
        var entry=local.dictionaryForDevice("banana");
        assertEquals("banana",entry.get("query"));assertFalse(((List<?>)entry.get("arpabet")).isEmpty());
    }
    @Test void toneMarksAndRuleScoringDoNotPunishUnclearOralPhrasing()throws Exception{
        assertEquals("lǜ",EducationCatalog.toneMarks("lu:4"));assertEquals("shuǐ",EducationCatalog.toneMarks("shui3"));
        var step=json.readTree("{\"kind\":\"EXACT\",\"accepted\":[\"5\",\"五\"]}");
        assertEquals(100,EducationService.ruleScore(step,"等于五。"));assertEquals(0,EducationService.ruleScore(step,"六"));
        assertNull(EducationService.ruleScore(step,"我刚才没听清"));
    }
    @Test void textPaginationPreservesTheOriginalText(){String original="这是一段完整的阅读内容。".repeat(40);assertEquals(original,String.join("",EducationRuntime.pages(original)));}
    @Test void missingRequiredTextAndContradictoryAiFeedbackCannotConfirmMastery()throws Exception{
        var step=catalog.lesson("primary-pinyin").path("steps").get(0);
        assertEquals(100,EducationService.ruleScore(step,"我的答案是明天"));
        assertEquals(0,EducationService.ruleScore(step,"文档。"));
        assertTrue(EducationService.confirmAnswer(step,"文档。"));
        assertFalse(EducationService.confirmAnswer(step,"我的答案是文档"));
        assertTrue(EducationService.gradeNeedsReview(step,"文档",new EducationAi.Grade(100,"不包含要求的明字。","test")));
        assertTrue(EducationService.gradeNeedsReview(json.readTree("{\"kind\":\"OPEN\"}"),"未知",new EducationAi.Grade(100,"回答错误，需要重新作答。","test")));
        assertFalse(EducationService.gradeNeedsReview(step,"明天",new EducationAi.Grade(100,"正确完成本题。","test")));
    }
    @Test void allTwentySixLettersExposeOfflineAudioWithoutWordLookup(){
        for(char letter='a';letter<='z';letter++){
            var value=catalog.dictionary(String.valueOf(letter));
            assertEquals(true,value.get("wordAudioAvailable"));assertEquals(true,value.get("spellAudioAvailable"));
            assertEquals(List.of(String.valueOf(letter).toUpperCase(Locale.ROOT)),value.get("letters"));
        }
    }
}
