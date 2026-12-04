package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;

/** Structured support report. Interpretations always retain their source and uncertainty. */
final class MonitorReportDetail {
    private MonitorReportDetail() { }
    static final int VERSION = 2;
    static final Set<String> DOMAINS = Set.of("EMOTION", "PEERS", "EXPRESSION", "COPING", "STRENGTHS", "CONTEXT");
    private static final Set<String> PLACEHOLDERS = Set.of("简短主题","对话中明确出现的线索（AI整理）","可能的理解，明确是推测","另一种合理解释","缺什么信息，不能得出什么结论","行动标题","具体一步","下一步","家长可以怎样开口","留意什么实际反应","练习标题","先问是否愿意","简单一步","何时停下并尊重拒绝","温和、非诱导的待核实问题","何时轻松回顾，而非保证改善","可观察的变化或需要继续核实的事");

    static Map<String,Object> parse(String raw, Set<String> ids, ObjectMapper json) throws Exception {
        if (raw == null || raw.length() > 30000) throw new IllegalArgumentException("INVALID_REPORT");
        JsonNode root=json.readTree(raw.strip().replaceFirst("^```(?:json)?\\s*","").replaceFirst("\\s*```$",""));
        if (root == null || root.path("schemaVersion").asInt()!=VERSION) throw new IllegalArgumentException("INVALID_REPORT");
        JsonNode observations=array(root,"observations",3);
        List<Map<String,Object>> basic=new ArrayList<>();
        for (JsonNode item:observations) basic.add(Map.of("text",text(item,"text",200),"kind","HYPOTHESIS","evidenceIds",json.convertValue(array(item,"evidenceIds",10),List.class)));
        Map<String,Object> result=MonitorAnalysisClient.validate(json.writeValueAsString(Map.of("observations",basic,"parentSuggestions",List.of(),"childActivities",List.of())),ids,json);
        if(root.has("calendarClues"))result.put("calendarClues",MonitorCalendarClues.parseHints(root.path("calendarClues"),ids));
        List<Map<String,Object>> detailed=new ArrayList<>();
        for(int i=0;i<observations.size();i++) {
            JsonNode item=observations.get(i);
            String domain=item.path("domain").asText();
            if(!DOMAINS.contains(domain))throw new IllegalArgumentException("INVALID_REPORT");
            @SuppressWarnings("unchecked") Map<String,Object> value=new LinkedHashMap<>((Map<String,Object>)((List<?>)result.get("observations")).get(i));
            value.put("observationId","O"+(i+1));
            value.put("title",text(item,"title",40)); value.put("domain",domain);
            value.put("interpretation",text(item,"interpretation",220));
            value.put("uncertainty",text(item,"uncertainty",220));
            value.put("alternatives",texts(item,"alternatives",2,180));
            detailed.add(value);
        }
        result.put("observations",detailed);
        List<Map<String,Object>> actions=new ArrayList<>();
        for(JsonNode item:array(root,"parentActions",3)) {
            List<String> steps=texts(item,"steps",3,180);
            if(steps.isEmpty())throw new IllegalArgumentException("INVALID_REPORT");
            Map<String,Object> action=new LinkedHashMap<>(Map.of("title",text(item,"title",40),"steps",steps,"sampleWords",text(item,"sampleWords",180),"observe",text(item,"observe",180)));
            JsonNode reference=item.path("observationIndex");
            if (reference.isIntegralNumber() && reference.canConvertToInt()) {
                int index=reference.intValue();
                if (index>=1 && index<=detailed.size())
                    action.put("observationId",detailed.get(index-1).get("observationId"));
            }
            actions.add(action);
        }
        List<Map<String,Object>> practices=new ArrayList<>();
        for(JsonNode item:array(root,"childPractices",2)) {
            List<String> steps=texts(item,"steps",3,180);
            if(steps.isEmpty())throw new IllegalArgumentException("INVALID_REPORT");
            practices.add(Map.of("title",text(item,"title",40),"invitation",text(item,"invitation",180),"steps",steps,"stopRule",text(item,"stopRule",180)));
        }
        if(actions.isEmpty() || practices.isEmpty())throw new IllegalArgumentException("INVALID_REPORT");
        putParentActions(result,actions);
        result.put("childPractices",practices);
        result.put("childActivities",practices.stream().map(a->a.get("title")+"："+String.join("；",castTexts(a.get("steps")))).toList());
        result.put("followUpQuestions",texts(root,"followUpQuestions",4,180));
        JsonNode review=root.path("reviewPlan");
        result.put("reviewPlan",Map.of("timeframe",text(review,"timeframe",180),"signals",texts(review,"signals",3,180)));
        result.put("schemaVersion",VERSION);
        return result;
    }
    static void putParentActions(Map<String,Object> result, List<? extends Map<?,?>> actions) {
        result.put("parentActions",actions);
        // Keep the legacy text projection in step with the grounded structured actions.
        result.put("parentSuggestions",actions.stream().map(a->a.get("title")+"："+String.join("；",castTexts(a.get("steps")))).toList());
    }
    @SuppressWarnings("unchecked") private static List<String> castTexts(Object value){return (List<String>)value;}
    private static JsonNode array(JsonNode root,String key,int max) {
        JsonNode value=root.path(key);
        if(!value.isArray() || value.size()>max)throw new IllegalArgumentException("INVALID_REPORT");
        return value;
    }
    private static List<String> texts(JsonNode root,String key,int max,int length) {
        List<String> out=new ArrayList<>();
        for(JsonNode value:array(root,key,max))out.add(checked(value,length));
        return out;
    }
    private static String text(JsonNode root,String key,int max){return checked(root.path(key),max);}
    private static String checked(JsonNode value,int max) {
        String text=MonitorAnalysisClient.safeText(value);
        if(text.length()>max || PLACEHOLDERS.contains(text.strip()))throw new IllegalArgumentException("INVALID_REPORT");
        return text;
    }
}
