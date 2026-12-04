package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.file.*;
import java.util.*;
import org.junit.jupiter.api.*;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import xiaozhi.modules.education.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class PetGamePresentationsTest {
    static final ObjectMapper JSON=new ObjectMapper();
    static EducationCatalog catalog;static PetGamePresentations presentations;
    @BeforeAll static void loadRealJavaCatalog()throws Exception{
        catalog=new EducationCatalog(JSON);presentations=new PetGamePresentations(JSON);
    }
    static JsonNode selected(String id,int index){return presentations.selectStatic(id,catalog.lesson(id),index);}
    @Test void actualJavaCatalogAndViewsMatchAll319ReviewedSourcesWithoutChangingOriginals()throws Exception{
        JsonNode data;
        try(var input=new ClassPathResource(PetGamePresentations.RESOURCE).getInputStream()){data=JSON.readTree(input);}
        var byKey=new HashMap<String,JsonNode>();
        for(var entry:data.path("entries"))assertNull(byKey.put(entry.path("lessonId").asText()+":"+entry.path("stepIndex").asInt(),entry));
        var courses=new LinkedHashMap<String,JsonNode>();
        for(int grade=0;grade<=12;grade++)for(var summary:catalog.lessons(grade)){
            String id=summary.get("id").toString();courses.putIfAbsent(id,catalog.lesson(id));
        }
        assertEquals(122,courses.size());int count=0,eligible=0,unsupported=0;
        var exports=new ArrayList<Map<String,Object>>();
        var db=mock(JdbcTemplate.class);var pets=new PetService(db,JSON,catalog,mock(EducationAi.class),mock(PlatformTransactionManager.class));
        for(var courseEntry:courses.entrySet()){
            String lesson=courseEntry.getKey();JsonNode course=courseEntry.getValue();String before=course.toString();
            var steps=course.path("steps");
            for(int index=0;index<steps.size();index++){
                var source=steps.get(index);var entry=byKey.get(lesson+":"+index);assertNotNull(entry,lesson+":"+index);
                assertEquals(PetGamePresentations.hash(source.path("question").asText()),entry.path("sourceQuestionSha256").asText());
                assertEquals(PetGamePresentations.hash(source.path("text").asText()),entry.path("sourceTextSha256").asText());
                assertEquals(PetGamePresentations.courseHash(lesson,course),entry.path("courseSemanticSha256").asText());
                var step=presentations.selectStatic(lesson,course,index);int actual=step.path("gamePresentation").path("stepIndex").asInt();
                var original=steps.get(actual);
                if(entry.path("eligible").asBoolean()){eligible++;assertEquals(index,actual);assertEquals(entry.path("question").asText(),step.path("question").asText());}
                else{unsupported++;assertEquals(2,actual);assertEquals("OPEN",step.path("kind").asText());}
                assertEquals(lesson+":"+actual,step.path("knowledgeId").asText());
                for(String field:List.of("title","text","kind","accepted","rubric","requiredText"))assertEquals(original.get(field),step.get(field),lesson+":"+index+" "+field);
                var row=Map.<String,Object>of("id",PetGamePresentations.hash(lesson+":"+index).substring(0,32),"child_id","c".repeat(32),"lesson_id",lesson,"step_json",step.toString());
                var view=pets.challengeView(row);
                assertEquals(view.get("text"),view.get("reply"));assertTrue(view.get("text").toString().contains(step.path("question").asText()));
                assertEquals(step.path("question").asText(),pets.gameQuestion(row,step));
                if("EXACT".equals(step.path("kind").asText())&&!step.path("accepted").isEmpty())
                    assertEquals(100,EducationService.ruleScore(step,step.path("accepted").get(0).asText()));
                exports.add(Map.of("lessonId",lesson,"requestedStepIndex",index,"actualStepIndex",actual,
                    "eligible",entry.path("eligible").asBoolean(),"question",step.path("question").asText(),"view",view));count++;
            }
            assertEquals(before,course.toString(),"Original curriculum mutated: "+lesson);
        }
        assertEquals(319,count);assertEquals(319,byKey.size());assertEquals(317,eligible);assertEquals(2,unsupported);
        String path=System.getenv("PET_TEST_PRESENTATION_EXPORT");
        if(path!=null){var out=Path.of(path);assertTrue(out.isAbsolute());assertEquals("E",out.getRoot().toString().substring(0,1).toUpperCase(Locale.ROOT));
            Files.writeString(out,JSON.writerWithDefaultPrettyPrinter().writeValueAsString(Map.of("actualJavaCatalog",true,"lessons",122,"steps",319,"eligible",317,"unsupported",2,"views",exports)),StandardOpenOption.CREATE_NEW);}
    }
    @Test void mathQuestionsContainPremisesWithoutTheWorkedResults(){
        String linear=selected("graded-8-math",0).path("question").asText();assertTrue(linear.contains("y等于2x加1"));assertFalse(linear.contains("y增加2"));
        String equation=selected("graded-9-math",0).path("question").asText();assertTrue(equation.contains("x的平方等于9"));assertFalse(equation.contains("负3"));
        String sequence=selected("graded-11-math",0).path("question").asText();assertTrue(sequence.contains("2、5、8、11"));assertFalse(sequence.contains("公差是3"));
        String sample=selected("graded-12-math",0).path("question").asText();assertTrue(sample.contains("3个红球、2个蓝球"));assertTrue(sample.contains("机会相同"));assertFalse(sample.contains("五分之三"));
        assertTrue(selected("unit-9-math-3",1).path("question").asText().contains("1到6的六个相同小球"));
        assertTrue(selected("unit-12-math-2",1).path("question").asText().contains("函数y等于x的平方"));
    }
    @Test void readingIncludesNecessaryOriginalsWithoutTranslationOrAnalysis(){
        String english=selected("graded-4-english",0).path("question").asText();assertTrue(english.contains("Birds fly in the sky."));assertFalse(english.contains("fly表示飞"));
        String chinese=selected("graded-3-chinese",0).path("question").asText();assertTrue(chinese.contains("小林轻轻推开门"));assertFalse(chinese.contains("写出了动作"));
        assertTrue(selected("primary-riddles",0).path("question").asText().contains("晴天收起来，雨天撑开来"));
    }
    @Test void changedGeometryUsesItsCurrentConditionsAndConsistentReferenceThroughProductionSelection(){
        var course=(ObjectNode)catalog.lesson("unit-3-math-2").deepCopy();var step=(ObjectNode)course.path("steps").get(0);
        step.put("text","长7.5厘米、宽2厘米，周长为19厘米。");step.putArray("accepted").add("19");
        var result=presentations.selectStatic("unit-3-math-2",course,0);
        assertTrue(result.path("question").asText().contains("长7.5厘米、宽2厘米"));assertFalse(result.path("question").asText().contains("19"));
        assertEquals(100,EducationService.ruleScore(result,"19"));assertEquals(result.path("question").asText(),presentations.question("unit-3-math-2",result));
        step.putArray("accepted").add("16");assertThrows(RuntimeException.class,()->presentations.selectStatic("unit-3-math-2",course,0));
        step.put("text","题设尚缺少尺寸。");assertThrows(RuntimeException.class,()->presentations.selectStatic("unit-3-math-2",course,0));
    }
    @Test void frozenQuestionAndScoringBindingsRejectAllRelevantTampering(){
        var original=selected("graded-8-math",0);
        for(String field:List.of("question","title","text","contextText","rubric","requiredText","wordGoal","accepted")){
            var changed=(ObjectNode)original.deepCopy();
            if(field.equals("accepted"))changed.putArray(field).add("999");else changed.put(field,"altered");
            assertThrows(RuntimeException.class,()->presentations.question("graded-8-math",changed),field);
        }
    }
    @Test void referencedPriorStepsAndTopicTitlesMustMatchTheWholeCourseFingerprint(){
        var course=(ObjectNode)catalog.lesson("unit-9-math-3").deepCopy();
        ((ObjectNode)course.path("steps").get(0)).put("text","样本空间已经改变。");
        assertThrows(RuntimeException.class,()->presentations.selectStatic("unit-9-math-3",course,1));
        var renamed=(ObjectNode)catalog.lesson("graded-8-math").deepCopy();renamed.put("title","different topic");
        assertThrows(RuntimeException.class,()->presentations.selectStatic("graded-8-math",renamed,1));
    }
    @Test void historicalFrozenFramesNeverAdoptChangedMetadata(){
        var old=selected("graded-8-math",0);var changed=new PetGamePresentations(JSON);
        org.springframework.test.util.ReflectionTestUtils.setField(changed,"reviewed",Map.of());
        assertEquals(old.path("question").asText(),changed.question("graded-8-math",old));
        assertThrows(RuntimeException.class,()->changed.selectStatic("graded-8-math",catalog.lesson("graded-8-math"),0));
    }
    @Test void unsupportedSampleQuestionsSelectTheActualReviewedStepOnTheSameCourse(){
        for(int requested:List.of(0,1)){
            var result=selected("unit-12-math-3",requested);assertEquals(2,result.path("gamePresentation").path("stepIndex").asInt());
            assertEquals("unit-12-math-3:2",result.path("knowledgeId").asText());assertEquals("OPEN",result.path("kind").asText());
            assertEquals(catalog.lesson("unit-12-math-3").path("steps").get(2).path("title"),result.path("title"));
        }
    }
    @Test void unreviewedInputsAndLegacyMeaningChangesHaveNoRawFallback(){
        assertThrows(RuntimeException.class,()->presentations.selectStatic("unknown",catalog.lesson("graded-8-math"),0));
        assertThrows(RuntimeException.class,()->presentations.question("unit-3-math-2",catalog.lesson("unit-3-math-2").path("steps").get(0)));
        var raw=catalog.lesson("primary-math").path("steps").get(0);assertEquals(raw.path("question").asText(),presentations.question("primary-math",raw));
        assertThrows(RuntimeException.class,()->presentations.question("graded-9-math",selected("graded-8-math",0)));
    }
    @Test void approvedConversationQuestionAndGradeSourceAreFrozenTogether(){
        var raw=JSON.createObjectNode();raw.put("title","知识核对");raw.put("question","3加2等于几？");raw.put("text","3加2等于5。");raw.put("kind","EXACT");raw.putArray("accepted").add("5");
        var frozen=presentations.conversation(raw);assertEquals(raw.path("question"),frozen.path("question"));
        assertEquals(100,EducationService.ruleScore(frozen,"5"));assertEquals(frozen.path("question").asText(),presentations.question("conversation",frozen));
        ((ObjectNode)frozen).putArray("accepted").add("9");assertThrows(RuntimeException.class,()->presentations.question("conversation",frozen));
    }
    @Test void presentationMetadataDoesNotCreateAnotherKnowledgeRewardIdentity(){
        var raw=JSON.createObjectNode();raw.put("title","冰的变化");raw.put("question","冰融化后变成什么？");raw.put("text","冰吸热会变成水。");raw.put("kind","EXACT");raw.putArray("accepted").add("水");
        var frozen=presentations.conversation(raw);
        assertEquals(PetService.knowledge(raw.toString()),PetService.knowledge(frozen.toString()));
    }
}
