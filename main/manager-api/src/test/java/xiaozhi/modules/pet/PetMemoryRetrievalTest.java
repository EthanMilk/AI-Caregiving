package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class PetMemoryRetrievalTest {
    @Test void anOlderRelevantApprovedFactWinsOverEightRecentUnrelatedFacts() {
        var db=mock(JdbcTemplate.class);var facts=new ArrayList<Map<String,Object>>();
        for(int i=0;i<8;i++)facts.add(Map.of("category","MILESTONE","content","完成了拼图"+i,"age_stage","10-13"));
        facts.add(Map.of("category","SKILL","content","学会了骑自行车","age_stage","6-9"));
        when(db.queryForList(anyString(),eq("child"),eq("10-13"))).thenReturn(facts);
        var growth=new PetGrowth(db,new ObjectMapper());
        String prompt=growth.prompt("child","10-13","骑自行车需要注意什么？");
        assertTrue(prompt.contains("自行车"));assertTrue(prompt.contains("6-9"));assertFalse(prompt.contains("拼图"));
        assertEquals("",growth.prompt("child","10-13","为什么月亮会变圆？"));
    }
}
