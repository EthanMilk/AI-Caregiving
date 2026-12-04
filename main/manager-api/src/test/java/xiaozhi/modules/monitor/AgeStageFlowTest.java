package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.*;
import org.mockito.MockedStatic;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import xiaozhi.modules.education.*;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Explicitly enabled only for this task's isolated schema; never production. */
class AgeStageFlowTest {
    static final String FAMILY="a670"+"f".repeat(28),CHILD="a670"+"c".repeat(28),AGENT="a670"+"a".repeat(28);
    JdbcTemplate db;MonitorService monitor;EducationService education;MockedStatic<SecurityUser> auth;
    String id(){return UUID.randomUUID().toString().replace("-","");}
    @BeforeEach void setup() throws Exception {
        String url=System.getenv("AGE_STAGE_TEST_JDBC_URL");Assumptions.assumeTrue(url!=null);
        assertTrue(url.startsWith("jdbc:mysql://127.0.0.1:23306/xiaozhi_ui_stage_test_20261102?"));
        db=new JdbcTemplate(new DriverManagerDataSource(url,System.getenv("AGE_STAGE_TEST_JDBC_USER"),System.getenv("AGE_STAGE_TEST_JDBC_PASSWORD")));
        db.update("DELETE FROM ai_monitor_family WHERE id=?",FAMILY);db.update("DELETE FROM ai_agent WHERE id=?",AGENT);
        db.update("INSERT INTO ai_monitor_family(id,name,owner_id) VALUES(?,'stage fixture',7)",FAMILY);
        db.update("INSERT INTO ai_monitor_member(family_id,user_id,role) VALUES(?,7,'OWNER'),(?,8,'VIEWER')",FAMILY,FAMILY);
        db.update("INSERT INTO ai_agent(id,agent_name,user_id) VALUES(?,'stage pet',7)",AGENT);
        db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,agent_id,state,cloud_consent,share_evidence,safety_contact_id) VALUES(?,?,'stage child','2014-01-01',?,'ACTIVE',1,1,7)",CHILD,FAMILY,AGENT);
        db.update("INSERT INTO ai_edu_profile(child_id,grade,semester,enabled,cloud_consent) VALUES(?,3,'上',1,1)",CHILD);
        ObjectMapper mapper=new ObjectMapper();monitor=new MonitorService(db,mapper);
        education=new EducationService(db,mapper,new EducationCatalog(mapper),mock(EducationAi.class));
        var libraryConstructor=Class.forName("xiaozhi.modules.education.FamilyReadingLibrary")
            .getDeclaredConstructor(JdbcTemplate.class,ObjectMapper.class);
        libraryConstructor.setAccessible(true);
        org.springframework.test.util.ReflectionTestUtils.setField(education,"familyReading",libraryConstructor.newInstance(db,mapper));
        auth=mockStatic(SecurityUser.class);auth.when(SecurityUser::getUserId).thenReturn(7L);
    }
    @AfterEach void close(){if(auth!=null)auth.close();if(education!=null)education.stop();if(db!=null){db.update("DELETE FROM ai_monitor_family WHERE id=?",FAMILY);db.update("DELETE FROM ai_agent WHERE id=?",AGENT);}}
    String session(String stage){String s=id();db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,revision,age_stage) VALUES(?,?,'fixture',?,1,?)",s,CHILD,s,stage);return s;}
    void report(String session){db.update("INSERT INTO ai_monitor_report(id,child_id,session_id,source_revision,model_id,body_json) VALUES(?,?,?,1,'fixture','{\"observations\":[],\"parentSuggestions\":[],\"childActivities\":[],\"limitations\":[]}')",id(),CHILD,session);}
    @Test void historyIsFilteredWithoutChangingTheDeviceOrChildIdentity(){
        String old=session("3-5"),current=session("10-13");report(old);report(current);
        var original=db.queryForMap("SELECT * FROM ai_monitor_child WHERE id=?",CHILD);
        var oldPage=(Map<?,?>)monitor.reports(CHILD,1,5,null,"3-5");assertEquals(1L,oldPage.get("total"));
        assertEquals(old,((Map<?,?>)((List<?>)oldPage.get("list")).getFirst()).get("session_id"));
        var info=(Map<?,?>)monitor.detail(CHILD,false,"3-5");assertEquals(true,info.get("historical"));assertEquals("10-13",info.get("current_age_stage"));
        assertEquals(original,db.queryForMap("SELECT * FROM ai_monitor_child WHERE id=?",CHILD));
        assertEquals(1L,((Map<?,?>)monitor.sessions(CHILD,1,5,"current")).get("total"));
    }
    @Test void notesAreStageSpecificVersionedAndProtectedByMembership(){
        monitor.saveAgeStage(CHILD,"3-5",Map.of("note","小时候的备注","revision",0));
        monitor.saveAgeStage(CHILD,"10-13",Map.of("note","当前阶段备注","revision",0));
        assertThrows(RuntimeException.class,()->monitor.saveAgeStage(CHILD,"3-5",Map.of("note","过时的写入","revision",0)));
        assertEquals(2,db.queryForObject("SELECT COUNT(*) FROM ai_child_age_stage WHERE child_id=?",Integer.class,CHILD));
        auth.when(SecurityUser::getUserId).thenReturn(8L);assertDoesNotThrow(()->monitor.ageStages(CHILD,"3-5"));
        assertThrows(RuntimeException.class,()->monitor.saveAgeStage(CHILD,"3-5",Map.of("note","越权","revision",1)));
        auth.when(SecurityUser::getUserId).thenReturn(9L);assertThrows(RuntimeException.class,()->monitor.ageStages(CHILD,"3-5"));
    }
    @Test void oldPlansCannotBecomeTheCurrentDevicePlan(){
        String plan=id();db.update("INSERT INTO ai_monitor_plan(id,child_id,goal,style,days,author_id,age_stage) VALUES(?,?,'FRIENDSHIP','GENTLE',7,7,'3-5')",plan,CHILD);
        assertThrows(RuntimeException.class,()->monitor.publish(CHILD,plan));
        assertNull(db.queryForObject("SELECT active_plan_id FROM ai_monitor_child WHERE id=?",String.class,CHILD));
    }
    @Test void learningAnswersInheritTheirRunStageEvenWhenReviewedLater(){
        for(String stage:List.of("3-5","10-13")){
            String run=id();db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage) VALUES(?,?,'fixture-lesson',3,?)",run,CHILD,stage);
            db.update("INSERT INTO ai_edu_answer(id,child_id,run_id,step_index,event_id,content,source) VALUES(?,?,?,0,?,'历史答案','TEXT')",id(),CHILD,run,id());
        }
        var records=(Map<?,?>)education.records(CHILD,1,"3-5");assertEquals(1,records.get("total"));
        var current=(Map<?,?>)education.records(CHILD,1,"current");assertEquals(1,current.get("total"));
        var workspace=(Map<?,?>)education.workspace(CHILD,"3-5");assertEquals(true,workspace.get("historical"));assertEquals(1,((List<?>)workspace.get("runs")).size());
    }
    @Test void ordinarySettingsSaveReusesConsentButCannotSilentlyExpandIt(){
        db.update("INSERT INTO ai_monitor_consent(id,child_id,actor_id,action,scope_json,policy_version,created_at) VALUES(?,?,7,'GRANTED','{\"cloud\":true,\"childNotice\":true,\"wakeStart\":true}','fixture','2026-01-01')",id(),CHILD);
        var form=new HashMap<String,Object>(Map.of("enabled",true,"shareEvidence",true,"retentionDays",30,"safetyContactId",7));
        var previous=db.queryForMap("SELECT policy_version,updated_at FROM ai_monitor_child WHERE id=?",CHILD);
        assertDoesNotThrow(()->monitor.consent(CHILD,form));
        assertEquals(previous,db.queryForMap("SELECT policy_version,updated_at FROM ai_monitor_child WHERE id=?",CHILD));
        form.put("retentionDays",90);assertThrows(RuntimeException.class,()->monitor.consent(CHILD,form));
        form.put("confirmed",true);assertDoesNotThrow(()->monitor.consent(CHILD,form));
        assertEquals(90,db.queryForObject("SELECT retention_days FROM ai_monitor_child WHERE id=?",Integer.class,CHILD));
    }
    @Test void readingHistoryNeverOverwritesEitherStagesSavedReadingPosition(){
        String book=id();
        db.update("INSERT INTO ai_edu_book(id,family_id,title,author,body_json,content_hash) VALUES(?,?,'fixture book','fixture','{\"title\":\"fixture book\",\"paragraphs\":[\"第一段\",\"第二段\"]}',?)",book,FAMILY,"0".repeat(64));
        db.update("INSERT INTO ai_edu_book_assignment(child_id,book_id,min_grade,max_grade,published_at) VALUES(?,?,1,12,CURRENT_TIMESTAMP)",CHILD,book);
        db.update("INSERT INTO ai_edu_bookmark(child_id,book_id,paragraph_index,age_stage) VALUES(?,?,1,'3-5'),(?,?,0,'10-13')",CHILD,book,CHILD,book);
        var read=(Map<?,?>)education.readWeb(CHILD,book,null,"3-5");assertEquals(1,read.get("index"));assertEquals(true,read.get("historical"));
        education.readWeb(CHILD,book,0,"3-5");
        assertEquals(1,db.queryForObject("SELECT paragraph_index FROM ai_edu_bookmark WHERE child_id=? AND book_id=? AND age_stage='3-5'",Integer.class,CHILD,book));
        assertEquals(0,db.queryForObject("SELECT paragraph_index FROM ai_edu_bookmark WHERE child_id=? AND book_id=? AND age_stage='10-13'",Integer.class,CHILD,book));
    }
}
