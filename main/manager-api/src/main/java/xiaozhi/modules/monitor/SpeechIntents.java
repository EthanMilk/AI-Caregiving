package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/** Packaged copy of the shared, versioned speech grammar. No model or tools. */
final class SpeechIntents {
    private static final JsonNode DEFINITIONS = load();
    private static final List<Map.Entry<String,String>> ORTHOGRAPHY = orthography();
    private static final Pattern PREFIX = prefix();
    private static final Pattern PAUSE = command("pausePattern", "pauseVerbs");
    private static final Pattern PAUSE_HESITATION = pauseHesitation();
    private static final Pattern STANDBY = command("sessionControlPattern", "standbyVerbs");
    private static final Pattern END_CHAT = command("sessionControlPattern", "endChatVerbs");
    private static final List<Setting> SETTINGS = settings();
    private record Setting(String kind, Pattern pattern) { }
    enum SessionControl { STANDBY, END_CHAT }

    private SpeechIntents() { }

    private static JsonNode load() {
        try (var input=SpeechIntents.class.getResourceAsStream("/speech/intents-v1.json")) {
            if(input==null) throw new IOException("SPEECH_INTENTS_MISSING");
            var result=new ObjectMapper().readTree(input);
            if(result.path("version").asInt()!=1) throw new IOException("SPEECH_INTENTS_VERSION");
            return result;
        } catch(IOException e) { throw new IllegalStateException("SPEECH_INTENTS_UNAVAILABLE", e); }
    }
    private static Pattern prefix() {
        var words=new ArrayList<String>();
        for(String key:List.of("assistantAliases","politePrefixes"))
            DEFINITIONS.path(key).forEach(word -> words.add(word.asText()));
        words.sort(Comparator.comparingInt(String::length).reversed());
        return Pattern.compile("^(?:"+String.join("|",words.stream().map(Pattern::quote).toList())+")");
    }
    private static List<Map.Entry<String,String>> orthography() {
        var entries=new ArrayList<Map.Entry<String,String>>();
        DEFINITIONS.path("orthography").fields().forEachRemaining(entry -> entries.add(Map.entry(entry.getKey(),entry.getValue().asText())));
        entries.sort(Comparator.comparingInt((Map.Entry<String,String> entry) -> entry.getKey().length()).reversed());
        return List.copyOf(entries);
    }
    static String comparisonSpelling(String text) {
        for(var entry:ORTHOGRAPHY) text=text.replace(entry.getKey(),entry.getValue());
        return text;
    }
    private static Pattern command(String key,String verbs) {
        var words=new ArrayList<String>();
        DEFINITIONS.path(verbs).forEach(word -> words.add(Pattern.quote(word.asText())));
        return Pattern.compile(DEFINITIONS.path(key).asText().replace("{verbs}",String.join("|",words)));
    }
    private static Pattern pauseHesitation() {
        var words=new ArrayList<String>();
        DEFINITIONS.path("pauseHesitations").forEach(word->words.add(Pattern.quote(word.asText())));
        String choices=String.join("|",words);
        return Pattern.compile("^(?:"+choices+"){1,2}|(?:"+choices+"){1,2}$");
    }
    private static List<Setting> settings() {
        var entries=new ArrayList<Setting>();
        DEFINITIONS.path("absoluteSettings").forEach(entry -> entries.add(new Setting(entry.path("kind").asText(),
            Pattern.compile(entry.path("pattern").asText().replace("{number}",DEFINITIONS.path("numberPattern").asText())))));
        return List.copyOf(entries);
    }
    static String normalize(String text) {
        String value=comparisonSpelling(text).strip().replaceAll("[，,。！!？?、\\s]", "");
        for(int i=0;i<3;i++) value=PREFIX.matcher(value).replaceFirst("");
        return value;
    }
    static Pattern settingPattern(String key) {
        return Pattern.compile(DEFINITIONS.path(key).asText().replace("{number}",DEFINITIONS.path("numberPattern").asText()));
    }
    static boolean quoted(String text) { return text.matches("(?s).*[“”‘’「」『』\"].*"); }
    static boolean pause(String text) {
        return !quoted(text) && PAUSE.matcher(normalize(PAUSE_HESITATION.matcher(normalize(text)).replaceAll(""))).matches();
    }
    static SessionControl sessionControl(String text) {
        if (quoted(text)) return null;
        String value = normalize(text);
        if (STANDBY.matcher(value).matches()) return SessionControl.STANDBY;
        if (END_CHAT.matcher(value).matches()) return SessionControl.END_CHAT;
        return null;
    }
    static boolean standby(String text) { return sessionControl(text) != null; }
    static Map<String,Object> absolute(String text) {
        if(quoted(text)) return null;
        String value=normalize(text);
        for(var entry:SETTINGS) {
            var match=entry.pattern().matcher(value);
            if(match.matches()) {
                int number=number(match.group(1));
                return number<0 ? Map.of("kind","INFO","reply","请使用零到一百之间的明确数值。")
                    : Map.of("kind",entry.kind(),"value",number);
            }
        }
        return null;
    }
    static int number(String raw) {
        String value=comparisonSpelling(raw).replace('两','二').replace('〇','零');
        int result;
        if(value.matches("[0-9]{1,4}")) result=Integer.parseInt(value);
        else if(value.matches("[零一二三四五六七八九]{1,3}")) {
            result=0;
            for(char ch:value.toCharArray()) result=result*10+"零一二三四五六七八九".indexOf(ch);
        } else if(value.equals("百") || value.equals("一百")) result=100;
        else if(value.matches("[一二三四五六七八九]?十[一二三四五六七八九]?")) {
            int ten=value.indexOf('十');
            result=(ten==0?1:"零一二三四五六七八九".indexOf(value.charAt(0)))*10
                +(ten==value.length()-1?0:"零一二三四五六七八九".indexOf(value.charAt(ten+1)));
        } else return -1;
        return result<=100 ? result : -1;
    }
}
