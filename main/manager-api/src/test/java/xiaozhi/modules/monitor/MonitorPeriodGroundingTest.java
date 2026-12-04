package xiaozhi.modules.monitor;

import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class MonitorPeriodGroundingTest {
    @Test void choicesAndOneSuccessDoNotEstablishInnerConflictOrStableAbility(){
        Map<String,Object> report=new LinkedHashMap<>(Map.of("observations",List.of(
            Map.of("text","一次拒绝，一次愿意","interpretation","孩子存在矛盾心理","evidenceIds",List.of("before","after")),
            Map.of("text","孩子说成功加入活动","interpretation","孩子有能力完成社交互动","evidenceIds",List.of("after")),
            Map.of("text","孩子自述加入同学的游戏","interpretation","孩子可能具备发起社交互动的意愿和初步能力，愿意在安全情境下尝试。","evidenceIds",List.of("after")))));
        MonitorPeriodReviews.groundPeriod(report,List.of(Map.of("id","before","role","CHILD","phase","BEFORE_PLAN"),Map.of("id","after","role","CHILD","phase","AFTER_PLAN")));
        for(var raw:(List<?>)report.get("observations")){
            var observation=(Map<?,?>)raw;assertTrue(observation.get("interpretation").toString().startsWith("可以先结合"));assertFalse(observation.get("text").toString().isBlank());
        }
    }
    @Test void aSingleTimePointCannotEstablishAChange(){
        Map<String,Object> report=new LinkedHashMap<>(Map.of("observations",List.of(Map.of("text","孩子说愿意尝试","interpretation","说明沟通已经改善","evidenceIds",List.of("after")))));
        MonitorPeriodReviews.groundPeriod(report,List.of(Map.of("id","after","role","CHILD","phase","AFTER_PLAN")));
        var observation=(Map<?,?>)((List<?>)report.get("observations")).getFirst();
        assertTrue(observation.get("interpretation").toString().contains("不足以比较"));
    }
    @Test void twoCitedPeriodsKeepTheTentativeInterpretation(){
        Map<String,Object> report=new LinkedHashMap<>(Map.of("observations",List.of(Map.of("text","两次表达不同","interpretation","可以核对表达变化是否与情境有关","evidenceIds",List.of("before","after")))));
        MonitorPeriodReviews.groundPeriod(report,List.of(Map.of("id","before","role","CHILD","phase","BEFORE_PLAN"),Map.of("id","after","role","CHILD","phase","AFTER_PLAN")));
        assertEquals("可以核对表达变化是否与情境有关",((Map<?,?>)((List<?>)report.get("observations")).getFirst()).get("interpretation"));
    }
}
