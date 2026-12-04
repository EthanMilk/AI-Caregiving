package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class MonitorCalendarCluesTest {
    final ObjectMapper json=new ObjectMapper();
    Map<String,Object> event(String id,String role,String text,String at){
        return new HashMap<>(Map.of("id",id,"role",role,"content",text,"created_at",LocalDateTime.parse(at)));
    }
    @Test void oneCitedTurnPerBeijingDayAndUrgencySurvivesLaterPositiveTurns(){
        var before=event("1","CHILD","我画画的时候特别开心","2026-10-31T23:59");
        var robot=event("2","ASSISTANT","明天上台分享你感觉怎么样？","2026-11-01T00:01");
        var concern=event("3","CHILD","有点紧张","2026-11-01T00:02");
        var urgent=event("4","CHILD","我现在需要大人陪同","2026-11-01T00:04");urgent.put("alert_level","URGENT");
        var last=event("5","CHILD","我现在放松多了","2026-11-01T00:06");
        var input=List.of(before,robot,concern,urgent,last);
        var rows=MonitorCalendarClues.segments(input,Map.of());
        assertEquals(2,rows.size());assertEquals(MonitorCalendarClues.Grade.GREEN,rows.getFirst().grade());
        assertEquals("4",rows.getLast().eventId());assertEquals(MonitorCalendarClues.Grade.RED,rows.getLast().grade());
        urgent.put("excluded",1);rows=MonitorCalendarClues.segments(input,Map.of());
        assertEquals("3",rows.getLast().eventId());assertEquals(MonitorCalendarClues.Scene.CLASS_TALK,rows.getLast().scene());
    }
    @Test void robotWordsQuotationsNegationAndKnowledgeAreNotIndependentSignals(){
        for(String text:List.of("一个季度有几个月？","我没有感到难过","我朋友说很害怕","我不知道他喜欢什么","嗯")){
            var r=MonitorCalendarClues.segments(List.of(event("a","AI","你现在很紧张吗","2026-10-10T09:20"),
                event("c","CHILD",text,"2026-10-10T09:21")),Map.of());
            assertEquals(MonitorCalendarClues.Grade.UNKNOWN,r.getFirst().grade(),text);
        }
        var child=event("c","CHILD","我现在很害怕","2026-10-10T09:21");
        var fiction=event("a","AI","我们来扮演故事里的角色","2026-10-10T09:20");
        assertEquals(MonitorCalendarClues.Grade.UNKNOWN,MonitorCalendarClues.segments(List.of(fiction,child),Map.of()).getFirst().grade());
        child.put("alert_level","URGENT");child.put("correction","我画画的时候很开心");
        assertEquals(MonitorCalendarClues.Grade.GREEN,MonitorCalendarClues.segments(List.of(child),Map.of()).getFirst().grade());
    }
    @Test void optionalModelSignalsOnlyKeepCitedChildIdsAndCannotCreateARedAlert()throws Exception{
        var clues=json.readTree("""
            [{"evidenceId":"A1","grade":"GREEN","scene":"PLAY"},{"evidenceId":"C9","grade":"ORANGE","scene":"FAMILY"},
             {"evidenceId":"C1","grade":"RED","scene":"SAFETY"},{"evidenceId":"C1","grade":"ORANGE","scene":"FRIENDS"}]
            """);
        var body=new HashMap<String,Object>();body.put("observations",List.of());
        body.put("calendarClues",MonitorCalendarClues.parseHints(clues,Set.of("C1")));MonitorAnalysisClient.restoreEvidence(body,Map.of("C1","live-event"));
        var hints=MonitorCalendarClues.storedHints(body.get("calendarClues"));
        assertEquals(Map.of("live-event",new MonitorCalendarClues.Hint(MonitorCalendarClues.Grade.ORANGE,MonitorCalendarClues.Scene.FRIENDS)),hints);
        var r=MonitorCalendarClues.segments(List.of(event("live-event","CHILD","我一想到这件事就心里发紧","2026-10-10T09:21")),hints);
        assertEquals(MonitorCalendarClues.Grade.ORANGE,r.getFirst().grade());
    }
}
