package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.*;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

/** Pagination contract without touching any live schema. */
class EducationPlanPagingTest {
    JdbcTemplate db; EducationService service;
    @BeforeEach void setup(){
        db=mock(JdbcTemplate.class);
        service=spy(new EducationService(db,new ObjectMapper(),mock(EducationCatalog.class),mock(EducationAi.class)));
        doReturn(Map.of("birth_date","2014-01-01","member_role","OWNER")).when(service).child("child",false);
        when(db.queryForObject(anyString(),eq(Long.class),any(Object[].class))).thenReturn(43L);
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of(Map.of("id","page-four-plan")));
    }
    @AfterEach void close(){service.stop();}
    @Test void pagesPastThirtyAndUsesTheSameAuthorizedScopeForCountAndRows(){
        var result=service.plans("child","10-13",4,10,"PAUSED","");
        assertEquals(43L,result.get("total"));assertEquals(4,result.get("page"));
        var sql=ArgumentCaptor.forClass(String.class);var args=ArgumentCaptor.forClass(Object[].class);
        verify(db).queryForList(sql.capture(),args.capture());
        assertTrue(sql.getValue().contains("age_stage='10-13'"));assertTrue(sql.getValue().contains("ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?"));
        assertArrayEquals(new Object[]{"child","PAUSED",10,30},args.getValue());
        verify(db).queryForObject(contains("age_stage='10-13'"),eq(Long.class),eq("child"),eq("PAUSED"));
    }
    @Test void escapesSearchWildcardsAndBoundsPageSize(){
        service.plans("child","6-9",0,999,"","100%_!");
        var args=ArgumentCaptor.forClass(Object[].class);
        verify(db).queryForList(contains("title LIKE ? ESCAPE '!'"),args.capture());
        assertArrayEquals(new Object[]{"child","%100!%!_!!%",50,0},args.getValue());
    }
    @Test void rejectsUnknownFiltersAndCannotSkipChildAuthorization(){
        assertThrows(RuntimeException.class,()->service.plans("child","10-13",1,10,"INVALID",""));
        doThrow(new IllegalArgumentException("not accessible")).when(service).child("other",false);
        assertThrows(IllegalArgumentException.class,()->service.plans("other","10-13",1,10,"",""));
        verifyNoInteractions(db);
    }
}
