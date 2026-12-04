package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.*;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.*;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Single-use, deliberately provisioned MySQL schema. A normal build runs the deterministic unit tests. */
@EnabledIfEnvironmentVariable(named="MONITOR_CALENDAR_TEST_SCHEMA",matches="mcal[a-f0-9]{20}")
class MonitorCalendarDatabaseTest {
    private JdbcTemplate db;
    private static final ZoneId ZONE=ChildAgeStages.ZONE;
    private void session(String id,String stage){
        db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,assent,revision,age_stage) VALUES(?,'child','synthetic',?,1,1,?)",id,id,stage);
    }
    private void turn(String id,String session,String role,String text,LocalDate day,String time){
        db.update("INSERT INTO ai_monitor_event(id,child_id,session_id,role,content,policy_version,created_at) VALUES(?,'child',?,?,?,1,?)",
            id,session,role,text,Timestamp.from(day.atTime(LocalTime.parse(time)).atZone(ZONE).toInstant()));
    }
    @Test void automaticallyBuildsLinkedDayAndMonthAndRechecksEveryDisclosure()throws Exception{
        String schema=System.getenv("MONITOR_CALENDAR_TEST_SCHEMA"),user=System.getenv("MONITOR_CALENDAR_TEST_USER");
        assertTrue(user.matches("mcu[a-f0-9]{20}"));
        var ds=new DriverManagerDataSource("jdbc:mysql://127.0.0.1:"+Integer.parseInt(System.getenv("MONITOR_CALENDAR_TEST_PORT"))+"/"+schema+
            "?connectionTimeZone=%2B08:00&forceConnectionTimeZoneToSession=true&useSSL=false&allowPublicKeyRetrieval=true",user,System.getenv("MONITOR_CALENDAR_TEST_PASSWORD"));
        db=new JdbcTemplate(ds);
        assertEquals(schema,db.queryForObject("SELECT DATABASE()",String.class));
        assertEquals(user+"@127.0.0.1",db.queryForObject("SELECT CURRENT_USER()",String.class));
        var grants=db.queryForList("SHOW GRANTS",String.class);
        assertEquals(2,grants.size());
        assertTrue(grants.stream().allMatch(g->!g.contains("WITH GRANT OPTION")&&(g.startsWith("GRANT USAGE ON *.* TO ")||g.contains(" ON `"+schema+"`.* TO "))));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()",Integer.class));
        db.execute("CREATE TABLE calendar_test_owner (id int PRIMARY KEY, state varchar(12) NOT NULL)");
        db.update("INSERT INTO calendar_test_owner VALUES(1,'CLAIMED')");
        try{
            new ResourceDatabasePopulator(new ClassPathResource("db/changelog/202610270900.sql"),new ClassPathResource("db/changelog/202610270901.sql")).execute(ds);
            db.execute("ALTER TABLE ai_monitor_session ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED'");
            // Reproduce a process interruption after the first MySQL DDL committed.
            if("column-only".equals(System.getenv("MONITOR_CALENDAR_MIGRATION_STATE")))
                db.execute("ALTER TABLE ai_monitor_session ADD COLUMN calendar_revision int NOT NULL DEFAULT -1");
            var migration=new ResourceDatabasePopulator(new ClassPathResource("db/changelog/202611281600.sql"));
            migration.execute(ds);
            migration.execute(ds);
            var json=new ObjectMapper();var monitor=new MonitorService(db,json);
            var calendar=new MonitorCalendarReports(db,monitor);var worker=new MonitorCalendarWorker(db,monitor,new DataSourceTransactionManager(ds));
            var today=LocalDate.now(ZONE);var first=today.withDayOfMonth(1);var last=first.minusDays(1);
            db.update("INSERT INTO ai_monitor_family(id,name,owner_id) VALUES('family','测试家庭',7)");
            db.update("INSERT INTO ai_monitor_member(family_id,user_id,role) VALUES('family',7,'OWNER'),('family',8,'GUARDIAN'),('family',9,'VIEWER')");
            db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,state,cloud_consent,share_evidence,retention_days,safety_contact_id) VALUES('child','family','示例孩子',?,'ACTIVE',1,1,90,7)",today.minusYears(11));
            session("s","10-13");session("q","10-13");session("private","10-13");session("otherstage","6-9");
            turn("g","s","CHILD","我画画的时候很开心",last,"23:59");turn("a","s","AI","明天上台分享，你感觉怎么样？",first,"08:01");
            turn("o","s","CHILD","有点紧张，想先练一下。",first,"08:02");turn("aa","s","AI","可以先听你练一遍。",first,"08:03");
            turn("q1","q","CHILD","一个季度有几个月？",first,"10:00");turn("r","private","CHILD","我现在需要可信任的大人陪着。",first,"16:14");
            turn("oldstage","otherstage","CHILD","我很喜欢画画",first,"09:00");
            db.update("INSERT INTO ai_monitor_alert(id,child_id,event_id,recipient_id,level,category) VALUES('alert','child','r',7,'URGENT','SAFE_CONTACT')");
            var actor=new AtomicLong(7);
            try(var auth=mockStatic(SecurityUser.class)){
                auth.when(SecurityUser::getUserId).thenAnswer(inv->actor.get());
                assertEquals(3,calendar.report("child","current","day",first.toString()).get("pending"));
                worker.updateReports();worker.updateReports();
                var day=calendar.report("child","current","day",first.toString());var month=calendar.report("child","current","month",YearMonth.from(first).toString());
                assertEquals(Map.of("RED",1,"ORANGE",1,"GREEN",0,"UNKNOWN",1),day.get("counts"));assertEquals(day.get("counts"),month.get("counts"));assertEquals(1,month.get("coveredDays"));
                assertEquals(1,calendar.report("child","current","month",YearMonth.from(last).toString()).get("total"));
                var conversation=calendar.messages("child","current","s","o",1,2,true);
                assertTrue(json.writeValueAsString(monitor.view(conversation)).contains("有点紧张"));
                actor.set(8);assertEquals(2,calendar.report("child","current","day",first.toString()).get("total"));
                assertThrows(RuntimeException.class,()->calendar.messages("child","current","private","r",1,20,true));
                actor.set(9);var viewer=calendar.report("child","current","day",first.toString());
                assertFalse(viewer.containsKey("excerpt"));assertFalse(json.writeValueAsString(viewer).contains("eventId"));
                assertThrows(RuntimeException.class,()->calendar.messages("child","current","s","o",1,20,true));
                actor.set(10);assertThrows(RuntimeException.class,()->calendar.report("child","current","day",first.toString()));
                actor.set(7);assertThrows(RuntimeException.class,()->calendar.messages("child","6-9","s","o",1,20,true));
                monitor.correct("child","o",Map.of("correction","我现在觉得很放松"));assertEquals(1,calendar.report("child","current","day",first.toString()).get("pending"));
                assertThrows(RuntimeException.class,()->calendar.messages("child","current","s","o",1,20,true));
                worker.updateReports();assertEquals(1,((Map<?,?>)calendar.report("child","current","day",first.toString()).get("counts")).get("GREEN"));
                monitor.correct("child","o",Map.of("excluded",true));worker.updateReports();
                assertEquals(2,calendar.report("child","current","month",YearMonth.from(first).toString()).get("total"));
                db.update("UPDATE ai_monitor_child SET share_evidence=0 WHERE id='child'");assertFalse(calendar.report("child","current","day",first.toString()).containsKey("excerpt"));
                assertThrows(RuntimeException.class,()->calendar.messages("child","current","private","r",1,20,false));
                db.update("UPDATE ai_monitor_child SET cloud_consent=0 WHERE id='child'");assertEquals(0,calendar.report("child","current","day",first.toString()).get("total"));
                db.update("UPDATE ai_monitor_child SET share_evidence=1,cloud_consent=1 WHERE id='child'");
                verifyLaterConversations(calendar,worker,monitor,today.getDayOfMonth()>=7?today:last.minusDays(1));
            }
        }finally{db.update("UPDATE calendar_test_owner SET state='CONSUMED' WHERE id=1 AND state='CLAIMED'");}
    }

    private void verifyLaterConversations(MonitorCalendarReports calendar,MonitorCalendarWorker worker,MonitorService monitor,LocalDate date)throws Exception{
        String[][] turns={
            {"07:12","我早上看到花盆里的种子发芽了，特别开心。"},
            {"10:24","今天画画的时候我很放松。"},
            {"13:06","我担心同桌会不愿意和我玩。"},
            {"16:20","我还是担心明天上台时忘词，想先跟你练一遍。"},
            {"17:10","一个季度有几个月？"},
            {"18:30","我和朋友一起踢球，玩得特别开心。"},
            {"19:45","我很喜欢和同学一起画画。"}
        };
        for(int i=0;i<turns.length;i++){
            String id="later"+i;session(id,"10-13");
            turn("before"+i,id,"AI","今天有什么想聊的吗？",date,"06:00");
            turn("child"+i,id,"CHILD",turns[i][1],date,turns[i][0]);
            turn("after"+i,id,"AI","我在听，你可以慢慢说。",date,"20:00");
        }
        for(int i=3;i<date.getDayOfMonth()-1;i+=3){
            String id="earlier"+i;session(id,"10-13");
            turn("e"+i,id,"CHILD",i%2==0?"我有点担心上台说话。":"我很喜欢一起踢球。",date.minusDays(i),"15:36");
        }
        worker.updateReports();worker.updateReports();
        var day=calendar.report("child","current","day",date.toString());
        assertEquals(Map.of("GREEN",4,"ORANGE",2,"RED",0,"UNKNOWN",1),day.get("counts"));
        assertEquals(7,day.get("total"));assertEquals(0,day.get("pending"));
        var month=calendar.report("child","current","month",YearMonth.from(date).toString());
        assertTrue((int)month.get("total")>=7);
        String file=System.getenv("MONITOR_CALENDAR_BROWSER_FIXTURE");
        if(file!=null){
            var messages=new LinkedHashMap<String,Object>();
            for(Object item:(List<?>)month.get("segments")){
                var row=(Map<?,?>)item;String id=row.get("eventId").toString();
                messages.put(id,calendar.messages("child","current",row.get("sessionId").toString(),id,1,20,true));
            }
            Files.writeString(Path.of(file),new ObjectMapper().writeValueAsString(monitor.view(Map.of("day",day,"month",month,"messages",messages,"selectedDay",date.toString()))));
        }
    }
}
