package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import java.util.regex.Pattern;

/** Shared normalization for learning controls; original ASR content is not rewritten. */
public final class LearningIntents {
    private static final JsonNode RULES=load();
    private static final Pattern PREFIX=prefix(false);
    private static final Pattern READING_PREFIX=prefix(true);
    private LearningIntents() { }
    private static JsonNode load(){
        try(var input=LearningIntents.class.getResourceAsStream("/education/learning-intents-v2.json")){
            var rules=new ObjectMapper().readTree(input);
            if(rules.path("version").asInt()!=2)throw new IllegalStateException("LEARNING_INTENT_VERSION");
            return rules;
        }catch(Exception e){throw new IllegalStateException("LEARNING_INTENTS_UNAVAILABLE",e);}
    }
    private static Pattern prefix(boolean reading){
        var values=new ArrayList<String>();RULES.path("politePrefixes").forEach(x->{if(!reading||!"我想听".equals(x.asText()))values.add(x.asText());});
        values.sort(Comparator.comparingInt(String::length).reversed());
        return Pattern.compile("^(?:"+String.join("|",values.stream().map(Pattern::quote).toList())+")");
    }
    public static String normalize(String value){
        return normalize(value,PREFIX);
    }
    private static String normalize(String value,Pattern prefix){
        String text=value.strip().replaceAll("[，,。！!？?、\\s]+$","");
        for(int i=0;i<3;i++)text=prefix.matcher(text).replaceFirst("");
        return text;
    }
    public static boolean action(String key,String text){return Pattern.matches(RULES.path("actions").path(key).asText("(?!)"),normalize(text));}
    static ReadingCommand reading(String text) {
        String value = normalize(text, READING_PREFIX).strip();
        var actions = RULES.path("readingActions");
        if (Pattern.matches(actions.path("rejectBook").asText(), value))
            return new ReadingCommand("rejectBook", "");
        var parts = value.split("[，,、；;。]\\s*", -1);
        if (parts.length == 2) {
            var first = reading(parts[0]);
            var second = reading(parts[1]);
            if ("shelf".equals(first.action()) && "ordinal".equals(second.action()))
                return new ReadingCommand("shelfSelect", second.target());
            if (Set.of("rejectBook","cancelledTitle").contains(first.action()) &&
                Set.of("title","restartTitle").contains(second.action())) return second;
            if ("cancelled".equals(first.action()) && "replay".equals(second.action())) return second;
        }
        var negative = Pattern.compile(RULES.path("readingNegation").asText()).matcher(value);
        boolean negated = negative.find();
        if (negated) value = value.substring(negative.end());
        value = value.replaceFirst("^(?:问一下|问)", "");
        var rules = actions.fields();
        while (rules.hasNext()) {
            var rule = rules.next();
            var match = Pattern.compile(rule.getValue().asText()).matcher(value);
            if (match.matches()) return new ReadingCommand(negated ? ("title".equals(rule.getKey()) ? "cancelledTitle" : "cancelled") : rule.getKey(),
                match.groupCount() == 0 ? "" : match.group(1));
        }
        return new ReadingCommand("", "");
    }
    record ReadingCommand(String action, String target) {}
    public static boolean readingCommand(String text) {
        return !Set.of("","readingQuestion").contains(reading(text).action());
    }
    public static boolean candidate(String text){
        String value=normalize(text);
        if(Set.of("继续","重播","再听").contains(value)||value.matches("^(?:不要|不用|别|不想).*")
            ||value.matches("^(?:(?:我(?:们)?|你(?:们)?|他(?:们)?|她(?:们)?)(?:家的?)?(?:孩子|宝宝)?|孩子|爸爸|妈妈)的名字.*"))return false;
        return action("englishDictionaryEntry",text)||action("reviewStart",text)||action("reviewResume",text)||Pattern.compile(RULES.path("candidatePattern").asText("(?!)")).matcher(value).find();
    }
    public static Integer index(String key,String text){
        var match=Pattern.compile(RULES.path("actions").path(key).asText("(?!)")).matcher(normalize(text));
        if(!match.matches())return null;
        return ordinal(match.group(1));
    }
    static Integer ordinal(String value) {
        value = value.replace('两', '二');
        try{return Integer.valueOf(value);}catch(NumberFormatException ignored){}
        if(value.matches("[一二三四五六七八九]百(?:零[一二三四五六七八九]|[一二三四五六七八九]十[一二三四五六七八九]?)?")){
            int base="零一二三四五六七八九".indexOf(value.charAt(0))*100;
            if(value.length()==2)return base;
            var remainder=ordinal(value.substring(value.charAt(2)=='零'?3:2));
            return remainder==null?null:base+remainder;
        }
        if(value.equals("十"))return 10;
        int at=value.indexOf('十');
        if(at>=0){int tens=at==0?1:"零一二三四五六七八九".indexOf(value.charAt(0));int ones=at==value.length()-1?0:"零一二三四五六七八九".indexOf(value.charAt(at+1));return tens<0||ones<0?null:tens*10+ones;}
        int n="零一二三四五六七八九".indexOf(value);return n<0?null:n;
    }
}
