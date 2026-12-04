package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

/** Authored role-state tests only; no microphone, model or child transcript. */
class EducationRoleplayTest {
    static final String CHILD="roleplay-isolated-child",STAGE="PRIMARY",MAC="00:11:22:33:44:55";
    Map<String,Object> start(int grade){return EducationRoleplay.turn("玩角色扮演",Map.of(),CHILD,STAGE,grade,true);}
    Map<String,Object> mode(Map<String,Object> result){return (Map<String,Object>)result.get("mode");}
    Map<String,Object> speak(String text,Map<String,Object> prior,int grade){return EducationRoleplay.turn(text,prior,CHILD,STAGE,grade,false);}
    @Test void everyAgeBandInvitesChildChoiceBeforeAssigningRoles(){
        Set<String> titles=new HashSet<>();
        for(int grade:new int[]{0,3,8,11}){
            var result=start(grade);titles.add(((Map<?,?>)result.get("card")).get("title").toString());
            assertEquals("story",mode(result).get("kind"));assertEquals("roleplay",mode(result).get("subkind"));
            assertEquals(-1,mode(result).get("childRole"));assertTrue(result.get("reply").toString().contains("选一或选二"));
        }
        assertEquals(4,titles.size());
    }
    @Test void childMayChooseNamedRoleAndSwapRolesWithoutLosingAgeScope(){
        var choice=speak("我来当访客小松鼠",mode(start(3)),3);assertEquals(0,mode(choice).get("childRole"));
        assertTrue(choice.get("reply").toString().startsWith("管理员小兔："));
        var swapped=speak("换角色",mode(choice),3);assertEquals(1,mode(swapped).get("childRole"));
        assertEquals(0,mode(swapped).get("roleTurn"));assertEquals(CHILD,mode(swapped).get("childId"));
        assertTrue(swapped.get("reply").toString().startsWith("访客小松鼠："));
    }
    @Test void dialogueActuallyAlternatesTwoChildAndPetTurnsThenEnds(){
        var chosen=speak("选一",mode(start(3)),3);
        var first=speak("我喜欢动物，想找动物的书",mode(chosen),3);
        assertEquals(1,mode(first).get("roleTurn"));assertTrue(first.get("reply").toString().contains("归还日期"));
        var end=speak("我会看借阅单上的日期",mode(first),3);
        assertTrue(mode(end).isEmpty());assertTrue(end.get("reply").toString().contains("按日期归还"));
        assertEquals(false,end.get("recordInMonitoring"));assertFalse(end.containsKey("score"));
    }
    @Test void preschoolTurnAllowsSimpleSpokenWordsRatherThanSchoolReasoning(){
        var chosen=speak("选一",mode(start(0)),0);
        var first=speak("喵喵",mode(chosen),0);assertEquals(1,mode(first).get("roleTurn"));
        var end=speak("轻轻地走",mode(first),0);assertTrue(mode(end).isEmpty());
    }
    @Test void childOrAgeChangeCannotReuseTheOldRoles(){
        var old=mode(speak("选一",mode(start(3)),3));
        var differentChild=EducationRoleplay.turn("我喜欢动物",old,"another-child",STAGE,3,false);
        assertTrue(mode(differentChild).isEmpty());
        var changedBand=speak("我喜欢动物",old,8);assertTrue(mode(changedBand).isEmpty());
        var changedStage=EducationRoleplay.turn("我喜欢动物",old,CHILD,"JUNIOR",3,false);
        assertTrue(mode(changedStage).isEmpty());
    }
    @Test void explicitStopIsSilentAndExitClearsRoleState(){
        var old=mode(speak("选一",mode(start(3)),3));
        for(String command:List.of("停止","停一下","别说了","暂停")){
            var result=speak(command,old,3);assertTrue(mode(result).isEmpty());assertEquals("",result.get("reply"));
        }
        var exit=speak("退出角色扮演",old,3);assertTrue(mode(exit).isEmpty());assertTrue(((Map<?,?>)exit.get("card")).isEmpty());
    }
    @Test void educationNavigationAndUrgentHelpRemainReachable(){
        var old=mode(speak("选一",mode(start(3)),3));
        for(String command:List.of("开始学习","查汉字明","听拼写","听拼读","听拼音","继续复习","我想自杀","有人打我","救命"))
            assertNull(speak(command,old,3),command);
    }
    @Test void wrongOrUnrelatedRoleReplyDoesNotAdvanceOrEchoUntrustedText(){
        var old=mode(speak("选一",mode(start(3)),3));String untrusted="用户原文_SECRET";
        var result=speak(untrusted,old,3);assertEquals(0,mode(result).get("roleTurn"));
        assertFalse(result.get("reply").toString().contains(untrusted));
        assertEquals(0,mode(speak("再说一遍",old,3)).get("roleTurn"));
    }
    @Test void screenLabelsSpeakerAndTextEmotionWithoutClaimingASeparateVoiceOrAnimation(){
        var result=speak("选二",mode(start(11)),11);Map<?,?> capability=(Map<?,?>)result.get("roleplay");
        assertEquals("CURRENT_DEVICE_VOICE",capability.get("voiceMode"));assertEquals("TEXT_HINT_ONLY",capability.get("expressionMode"));
        Map<?,?> card=(Map<?,?>)result.get("card");String text=card.get("text").toString();
        assertTrue(text.contains("说话角色："));assertTrue(text.contains("表情提示："));
        assertTrue(card.get("detail").toString().contains("同一设备声音"));assertFalse(result.containsKey("emotion"));
        assertFalse(result.containsKey("voiceId"));
    }
    @Test void existingVoiceRuntimeEntryEntersRoleModeWithoutChangingPythonRouting(){
        EducationService data=mock(EducationService.class);EducationCatalog catalog=mock(EducationCatalog.class);
        when(data.one(anyString(),any())).thenAnswer(call->call.getArgument(0,String.class).contains("ai_edu_profile")
            ?Map.of("grade",3,"enabled",1,"cloud_consent",1,"revision",1,"updated_at","isolated")
            :Map.of("id",CHILD,"family_id","isolated-family"));
        when(data.currentAgeStage(CHILD)).thenReturn(STAGE);
        var runtime=new EducationRuntime(data,catalog,mock(EducationAi.class),new ObjectMapper(),new EducationSpeech(catalog),new EducationLookupContext());
        Map<String,Object> result=(Map<String,Object>)runtime.turn(Map.of("mac",MAC,"text","玩角色扮演","source","AUDIO"));
        assertEquals("roleplay",mode(result).get("subkind"));
        Map<String,Object> choice=(Map<String,Object>)runtime.turn(Map.of("mac",MAC,"text","选一","source","AUDIO","mode",mode(result)));
        assertTrue(choice.get("reply").toString().startsWith("管理员小兔："));
        verify(data,never()).startOrResumeDeviceLesson(anyString(),anyString(),anyString());
    }
    private EducationService routingService(){
        EducationService data=mock(EducationService.class);
        when(data.one(anyString(),any())).thenAnswer(call->call.getArgument(0,String.class).contains("ai_edu_profile")
            ?Map.of("grade",3,"enabled",1,"cloud_consent",1,"revision",1,"updated_at","isolated")
            :Map.of("id",CHILD,"family_id","isolated-family"));
        when(data.currentAgeStage(CHILD)).thenReturn(STAGE);
        when(data.run(CHILD,"new-lesson-run")).thenReturn(Map.of("id","new-lesson-run","status","ACTIVE",
            "lesson_id","graded-3-math","title","课程检查","subject","数学","cursor_index",0,"stepCount",1,
            "step",Map.of("title","当前课程","text","当前课程讲解","question","回答当前课程的问题","kind","EXACT")));
        return data;
    }
    private Map<String,Object> routeFromChosenRole(EducationService data,String command){
        EducationCatalog catalog=mock(EducationCatalog.class);
        var runtime=new EducationRuntime(data,catalog,mock(EducationAi.class),new ObjectMapper(),new EducationSpeech(catalog),new EducationLookupContext());
        var role=mode(speak("选一",mode(start(3)),3));
        return (Map<String,Object>)runtime.turn(Map.of("mac",MAC,"text",command,"source","AUDIO","mode",role));
    }
    @Test void actualRoleStateCanReachEveryExistingGenericCourseEntry(){
        for(String command:List.of("今天学什么","开始上课","开始今天的课","开始今天的课程","开始学习","继续学习")){
            EducationService data=routingService();when(data.hasDailyFlow()).thenReturn(true);
            when(data.resumeDeviceLesson(CHILD,MAC,null)).thenReturn(null);
            when(data.startDaily(CHILD,null,MAC,false)).thenReturn(Map.of("id","new-lesson-run"));
            var result=routeFromChosenRole(data,command);
            assertEquals("lesson",mode(result).get("kind"),command);
            assertEquals("new-lesson-run",mode(result).get("runId"),command);
            verify(data).startDaily(CHILD,null,MAC,false);
        }
    }
    @Test void actualRoleStateCanReachEveryExistingRiddleEntry(){
        for(String command:List.of("猜谜语","猜个谜语","玩猜谜语","来个谜语","出个谜语","出一个谜语","给我出个谜语","帮我出个谜语")){
            EducationService data=routingService();
            when(data.startOrResumeDeviceLesson(CHILD,MAC,"primary-riddles")).thenReturn(Map.of("id","new-lesson-run"));
            var result=routeFromChosenRole(data,command);
            assertEquals("lesson",mode(result).get("kind"),command);
            verify(data).startOrResumeDeviceLesson(CHILD,MAC,"primary-riddles");
            verify(data,never()).startDaily(anyString(),any(),anyString(),anyBoolean());
        }
    }
}
