package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EducationDisplayRepairTest {
    @Test void currentPythagoreanQuestionIsNeverAnExplanationPageTail(){
        String text="先看当前这一步的条件：直角三角形的两条直角边长为3和4时，斜边平方等于9加16，即25，斜边长5。 这次只回答一个问题：";
        String question="这个直角三角形斜边长是多少？";
        var screens=EducationRuntime.lessonPages(text+question,question);
        assertEquals("问题："+question,screens.getLast());
        String explanation=String.join("",screens.subList(0,screens.size()-1));
        assertTrue(explanation.contains("两条直角边长为3和4"));
        assertTrue(explanation.contains("斜边长5"));
        assertFalse(explanation.contains(question));
        assertFalse(explanation.endsWith("这次只回答一个问题："));
    }
    @Test void questionsAtFormer88CharacterBoundariesRemainWhole(){
        for(int n:List.of(0,1,70,80,87,88,89,175,300)){
            String body="解".repeat(n),question="这个数列的公比是多少？";
            var screens=EducationRuntime.lessonPages(body,question);
            assertEquals("问题："+question,screens.getLast());
            assertEquals(body,String.join("",screens.subList(0,screens.size()-1)));
            assertTrue(screens.size()<=8);
        }
    }
    @Test void all108FoundationCoursesKeepNativeCompatibleSeparateQuestions()throws Exception{
        var catalog=new EducationCatalog(new ObjectMapper());Set<String> seen=new HashSet<>();
        for(int grade=1;grade<=12;grade++)for(var lesson:catalog.lessons(grade)){
            String id=lesson.get("id").toString();
            if(!id.startsWith("unit-")&&!id.startsWith("graded-"))continue;
            seen.add(id);
            for(var step:catalog.lesson(id).path("steps"))for(String mode:List.of("text","simple","hint","example","scaffold")){
                String body=step.path(mode).asText(),question=step.path("question").asText();
                if(body.isBlank())continue;
                var screens=EducationRuntime.lessonPages(body,question);
                assertEquals("问题："+question,screens.getLast(),id+" "+mode);
                assertTrue(screens.size()<=8,id+" "+mode);
                for(var screen:screens)assertTrue(screen.getBytes(StandardCharsets.UTF_8).length<=400,id+" "+mode);
            }
        }
        assertEquals(108,seen.size());
    }
    @Test void supplementaryGlyphsArePreservedAtExplanationBoundaries(){
        String body="解".repeat(87)+"😀"+"后续说明",question="这个符号😀表示什么？";
        var screens=EducationRuntime.lessonPages(body,question);
        assertEquals(body,String.join("",screens.subList(0,screens.size()-1)));
        assertEquals("问题："+question,screens.getLast());
        for(String screen:screens)for(int i=0;i<screen.length();i++){
            if(Character.isHighSurrogate(screen.charAt(i)))assertTrue(i+1<screen.length()&&Character.isLowSurrogate(screen.charAt(++i)));
            else assertFalse(Character.isLowSurrogate(screen.charAt(i)));
        }
    }
    @Test void pronounRecognitionIsNotSavedAsANumericAnswerButUnitsRemainAllowed()throws Exception{
        var mapper=new ObjectMapper();
        var numeric=mapper.readTree("{\"kind\":\"EXACT\",\"accepted\":[\"5\",\"五\"]}");
        assertTrue(EducationRuntime.unclearSpokenNumericAnswer(numeric,"我的答案是我",true));
        assertTrue(EducationRuntime.unclearSpokenNumericAnswer(numeric,"我的答案是苹果",true));
        assertTrue(EducationRuntime.unclearSpokenNumericAnswer(numeric,"我",false));
        assertFalse(EducationRuntime.unclearSpokenNumericAnswer(numeric,"等于五",false));
        assertFalse(EducationRuntime.unclearSpokenNumericAnswer(numeric,"我的答案是5厘米",true));
        assertFalse(EducationRuntime.unclearSpokenNumericAnswer(numeric,"我的答案是五厘米",true));
        assertFalse(EducationRuntime.unclearSpokenNumericAnswer(mapper.readTree("{\"kind\":\"OPEN\"}"),"我的答案是我",true));
        assertFalse(EducationRuntime.unclearSpokenNumericAnswer(mapper.readTree("{\"kind\":\"EXACT\",\"accepted\":[\"苹果\"]}"),"我的答案是苹果",true));
    }
    @Test void firstReconnectAnswerRequiresCurrentQuestionButNavigationCanResume(){
        assertTrue(EducationRuntime.reconnectLessonControl("下一题","请帮我下一题吧"));
        assertTrue(EducationRuntime.reconnectLessonControl("讲简单一点","请帮我讲简单一点吧"));
        assertTrue(EducationRuntime.reconnectLessonControl("简单","请帮我简单。"));
        assertTrue(EducationRuntime.reconnectLessonControl("讲简单一些","讲简单一些"));
        assertFalse(EducationRuntime.lessonHelp("简单。"));
        assertTrue(EducationRuntime.reconnectLessonControl("重新回答","重新回答"));
        assertFalse(EducationRuntime.reconnectLessonControl("我的答案是16","我的答案是16"));
        assertFalse(EducationRuntime.reconnectLessonControl("我的答案是简单一点","我的答案是简单一点"));
        assertFalse(EducationRuntime.reconnectLessonControl("16","16"));
    }
}
