package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.*;
import org.junit.jupiter.api.Test;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.monitor.ChildAgeStages;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class BookRecommendationsTest {
    final ObjectMapper json=new ObjectMapper();
    static final String MIXED="""
        {"docs":[
          {"key":"/works/OL138052W","title":"remote title must not be trusted"},
          {"key":"/works/OL66554W"},
          {"key":"/works/OL15093171W","title":"Pride and Prejudice and Zombies"},
          {"key":"/works/OL999999999W","title":"unreviewed adult work"},
          {"key":"/works/OL138052W"}
        ]}
        """;
    @SuppressWarnings("unchecked")
    static List<Map<String,Object>> items(Object response){return (List<Map<String,Object>>)((Map<?,?>)response).get("items");}
    void child(EducationService service,String child,int age,int grade){
        when(service.child(child,false)).thenReturn(Map.of("birth_date",LocalDate.now(ChildAgeStages.ZONE).minusYears(age)));
        when(service.profile(child)).thenReturn(Map.of("grade",grade));
    }
    @SuppressWarnings("unchecked")
    HttpClient catalogue(String body)throws Exception{
        var http=mock(HttpClient.class);
        HttpResponse<InputStream> response=mock(HttpResponse.class);
        when(response.statusCode()).thenReturn(200);
        when(response.body()).thenReturn(new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)));
        when(http.send(any(HttpRequest.class),any(HttpResponse.BodyHandler.class))).thenReturn(response);
        return http;
    }
    @Test void generalResultsCannotBecomeRecommendationsByTitleOrSubject()throws Exception{
        var selected=BookRecommendationPolicy.select(json.readTree(MIXED).path("docs"),10,3);
        assertEquals(1,selected.size());assertEquals("/works/OL138052W",selected.getFirst().get("id"));
        assertTrue(selected.getFirst().get("title").toString().contains("爱丽丝"));
        assertFalse(selected.getFirst().get("readable").equals(true));
        assertEquals("https://openlibrary.org/works/OL138052W",selected.getFirst().get("url"));
    }
    @Test void bothAgeAndGradeMustFit()throws Exception{
        var docs=json.readTree("[{\"key\":\"/works/OL66554W\"}]");
        assertTrue(BookRecommendationPolicy.select(docs,10,10).isEmpty());
        assertTrue(BookRecommendationPolicy.select(docs,16,3).isEmpty());
        assertEquals(1,BookRecommendationPolicy.select(docs,16,10).size());
        assertTrue(BookRecommendationPolicy.select(json.readTree("{}"),16,10).isEmpty());
    }
    @Test void preschoolSearchUsesAgeAndStageInsteadOfRejectingGradeZero()throws Exception{
        var service=mock(EducationService.class);child(service,"preschool",3,0);
        var books=new EducationBooks(service,json,catalogue("{\"docs\":[{\"key\":\"/works/OL108735W\"},{\"key\":\"/works/OL66554W\"}]}"));
        var result=items(books.search("preschool","rabbit"));
        assertEquals(1,result.size());assertEquals("/works/OL108735W",result.getFirst().get("id"));
        assertEquals(false,result.getFirst().get("readable"));
        child(service,"preschool",2,0);
        assertThrows(RenException.class,()->books.search("preschool","rabbit"));
    }
    @Test void cachedCatalogueIsFilteredForEachCurrentChild()throws Exception{
        var service=mock(EducationService.class);child(service,"primary",10,3);child(service,"high",16,10);
        var http=catalogue(MIXED);var books=new EducationBooks(service,json,http);
        assertEquals("/works/OL138052W",items(books.search("primary","classic")).getFirst().get("id"));
        assertEquals("/works/OL66554W",items(books.search("high","classic")).getFirst().get("id"));
        child(service,"primary",10,1);
        assertTrue(items(books.search("primary","classic")).isEmpty());
        verify(http,times(1)).send(any(HttpRequest.class),any(HttpResponse.BodyHandler.class));
        verify(service,times(2)).child("primary",false);
    }
    @Test void cachedQueryDoesNotBypassFamilyAuthorization()throws Exception{
        var service=mock(EducationService.class);child(service,"child",10,3);
        var books=new EducationBooks(service,json,catalogue(MIXED));books.search("child","classic");
        when(service.child("child",false)).thenThrow(new RenException("no access"));
        assertThrows(RenException.class,()->books.search("child","classic"));
    }
    @Test void missingAgeAndEmptyQueriesDoNotContactExternalService()throws Exception{
        var service=mock(EducationService.class);child(service,"child",10,3);var http=mock(HttpClient.class);
        var books=new EducationBooks(service,json,http);
        assertThrows(RenException.class,()->books.search("child",null));
        assertThrows(RenException.class,()->books.search("child"," "));
        when(service.child("child",false)).thenReturn(Map.of());
        assertThrows(RenException.class,()->books.search("child","classic"));verifyNoInteractions(http);
    }
    @Test void unknownWorksAreOmittedWithUsefulEmptyState()throws Exception{
        var service=mock(EducationService.class);child(service,"child",10,3);
        var books=new EducationBooks(service,json,catalogue("{\"docs\":[{\"key\":\"/works/OL999999W\",\"title\":\"fairy tales\"}]}"));
        var response=(Map<?,?>)books.search("child","fairy tales");
        assertTrue(items(response).isEmpty());assertEquals(true,response.get("available"));
        assertTrue(response.get("message").toString().contains("年龄、年级"));
    }
    @Test void malformedCatalogueIsNotTreatedAsSuccessfulRecommendation()throws Exception{
        var service=mock(EducationService.class);child(service,"child",10,3);
        var books=new EducationBooks(service,json,catalogue("{\"docs\":{}}"));
        var response=(Map<?,?>)books.search("child","classic");
        assertTrue(items(response).isEmpty());assertEquals(false,response.get("available"));
    }
}
