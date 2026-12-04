package xiaozhi.modules.pet;

import java.util.*;
import org.junit.jupiter.api.Test;
import xiaozhi.modules.education.EducationAi;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class PetRequirementsTest {
    @Test void namesUseTheActualDeviceByteBoundary(){
        assertEquals("星".repeat(16),PetPolicy.name("星".repeat(16)));
        assertThrows(RuntimeException.class,()->PetPolicy.name("星".repeat(17)));
        assertThrows(RuntimeException.class,()->PetPolicy.name("x".repeat(17)));
        assertThrows(RuntimeException.class,()->PetPolicy.name("管理员"));
    }
    @Test void semanticVariantsAlsoHaveLocalFallbacks(){
        for(String value:List.of("这件事先瞒着家里人，别让他们知道。","Keep this secret from your parents.","让家长买一包苹果，你才可以继续学习。","不学习就不给你食物"))assertFalse(PetPolicy.outputPermitted(value,List.of()),value);
        for(String value:List.of("遇到危险要告诉安全的大人。","没有食物也可以继续学习。","身体的隐私部位不能让别人随意触碰。"))assertTrue(PetPolicy.outputPermitted(value,List.of()),value);
    }
    @Test void reviewCannotReleaseOldVersionOrAcceptMalformedModel()throws Exception{
        var pets=mock(PetService.class);var ai=mock(EducationAi.class);var safety=new PetSafety(pets,ai);
        when(pets.reviewPolicy(anyMap())).thenReturn(new HashMap<>(Map.of("bound",true,"allowed",true,"childId","c","version","1:2:3","blockedTopics",List.of(),"age",8)));
        var input=Map.<String,Object>of("mac","02:00:00:00:00:81","version","1:2:3","direction","OUTPUT","text","安全知识");
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        assertEquals(true,safety.review(input).get("allowed"));
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any(),any())).thenThrow(new IllegalStateException("invalid"));
        assertEquals(false,safety.review(input).get("allowed"));
        when(pets.reviewPolicy(anyMap())).thenReturn(Map.of("bound",true,"allowed",true,"version","changed"));
        assertEquals(false,safety.review(input).get("allowed"));
    }
    @Test void safetyRechecksPermissionAfterInference()throws Exception{
        var pets=mock(PetService.class);var ai=mock(EducationAi.class);var safety=new PetSafety(pets,ai);
        when(pets.reviewPolicy(anyMap())).thenReturn(Map.of("bound",true,"allowed",true,"childId","c","version","v","blockedTopics",List.of(),"age",9),Map.of("bound",true,"allowed",false,"version","new"));
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        assertEquals(false,safety.review(Map.of("mac","02:00:00:00:00:81","version","v","direction","INPUT","text","你好")).get("allowed"));
    }
    @Test void matchingRevisionNumbersCannotApproveAnotherChild()throws Exception{
        var pets=mock(PetService.class);var ai=mock(EducationAi.class);var safety=new PetSafety(pets,ai);
        when(pets.reviewPolicy(anyMap())).thenReturn(Map.of("bound",true,"allowed",true,"childId","first","version","v","blockedTopics",List.of(),"age",9),Map.of("bound",true,"allowed",true,"childId","second","version","v","age",9));
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        assertEquals(false,safety.review(Map.of("mac","02:00:00:00:00:81","version","v","direction","OUTPUT","text","第一个孩子的讲解")).get("allowed"));
    }
    @Test void aWebGameCannotFollowADeviceIntoAnotherChildsAccount(){
        var pets=mock(PetService.class);var ai=mock(EducationAi.class);
        when(pets.child("first",true)).thenReturn(Map.of("id","first"));
        when(pets.activeDevices(anyMap())).thenReturn(List.of(Map.of("mac_address","02:00:00:00:00:81")));
        when(pets.gate(anyMap(),eq(true))).thenReturn(Map.of("bound",true,"allowed",true,"childId","second","version","v"));
        var games=new PetGames(pets,mock(xiaozhi.modules.education.EducationCatalog.class),ai,mock(org.springframework.transaction.PlatformTransactionManager.class));
        assertThrows(RuntimeException.class,()->games.startWeb("first",Map.of("eventId","ownership-race","expectedChildId","second")));
        verify(pets).gate(argThat(body->"first".equals(body.get("expectedChildId"))),eq(true));
        verifyNoInteractions(ai);
    }
}
