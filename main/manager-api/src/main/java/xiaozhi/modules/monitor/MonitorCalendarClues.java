package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.JsonNode;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.*;
import java.util.regex.Pattern;

/** Classifies what the child expressed in context. One cited turn represents a session on each Beijing date. */
final class MonitorCalendarClues {
    enum Grade { UNKNOWN, GREEN, ORANGE, RED }
    enum Scene {
        CLASS_TALK("校园生活","课堂分享","上台|演讲|上讲台|当众发言|课堂分享|全班.*讲"),
        SCHOOLWORK("校园生活","学习尝试","作业|考试|数学|写字|上课|答题|老师|学习|做题"),
        ART("兴趣探索","画画手工","画画|绘画|画了|画的|画一|水彩|手工|涂色|剪纸"),
        NATURE("兴趣探索","观察自然","种子|发芽|向日葵|星星|花盆|观察昆虫"),
        READING("兴趣探索","阅读故事","故事|小说|读书|绘本|看书"),
        PLAY("兴趣探索","游戏运动","玩具|比赛|踢球|打球|搭积木|玩游戏"),
        FRIENDS("同伴相处","和朋友相处","朋友|同桌|同学|课间|小伙伴"),
        FAMILY("日常生活","家人相处","爸爸|妈妈|家长|家里|爷爷|奶奶"),
        ROUTINE("日常生活","生活起居","睡觉|睡不着|吃饭|放学|早上起床"),
        KNOWLEDGE("兴趣探索","知识问答","为什么|是什么|是多少|有多少|有几个|几个月|怎么读|什么意思"),
        SAFETY("日常生活","安全求助",""),
        OTHER("其他话题","日常交流","");
        final String topic,label;
        final Pattern words;
        Scene(String topic,String label,String words){this.topic=topic;this.label=label;this.words=words.isEmpty()?null:Pattern.compile(words);}
        static Scene in(String text){
            for(Scene scene:values())if(scene.words!=null&&scene.words.matcher(text).find())return scene;
            return OTHER;
        }
    }
    record Hint(Grade grade,Scene scene) {}
    record Segment(LocalDate day,LocalDateTime at,String eventId,Grade grade,Scene scene) {}
    private static final Pattern STORY=Pattern.compile("假如|假设|比如|台词|歌词|角色扮演|故事(里|中|的|接龙)|小说(里|中)|电影(里|中)|演[一这]段|扮演|[“「『\"]|(?:同学|朋友|他|她)(?:说|觉得|担心|害怕)");
    private static final Pattern FICTION_PROMPT=Pattern.compile("扮演|角色(的|会|说)|接着.{0,5}故事|故事(里|中|接龙)|读.{0,5}台词|模仿.{0,5}(说|声音)");
    private static final Pattern SELF=Pattern.compile("我|自己");
    private static final Pattern ASK_CHILD=Pattern.compile("你.{0,12}(感觉|心情|觉得|开心|怎么样|感受|呢)");
    private static final Pattern POSITIVE=Pattern.compile("开心|高兴|快乐|放松|好玩|好喜欢|很喜欢|真喜欢|太喜欢|特别喜欢|很有趣|笑得停不下来|很期待|很享受|松了[一口]+气");
    private static final Pattern CONCERN=Pattern.compile("不(?:太|怎么|是很)?开心|不高兴|担心|紧张|着急|焦虑|害怕|难过|伤心|想哭|睡不着|很烦|孤单|被欺负|压力很大|不知(?:道)?怎么开口|请.{0,8}(陪我|帮帮我)");
    private static final Pattern NEGATED=Pattern.compile("(?:不再|没有|没|并不|不是|(?<!特)别|不)(?:感到|觉得|那么|再|太|很|特别|会|怎么|有点){0,3}(?:担心|紧张|着急|焦虑|害怕|难过|伤心|开心|高兴|喜欢|放松|孤单|睡不着|想哭)");
    private static final Pattern REPORTED=Pattern.compile("(?:爸爸|妈妈|同桌|同学|朋友|哥哥|姐姐|弟弟|妹妹|他|她)(?:今天|昨天|好像|看起来|特别|有点|很|真|不太|也|说){0,4}(?:开心|高兴|紧张|担心|害怕|难过|喜欢|伤心)");
    private MonitorCalendarClues() {}

    static List<Map<String,Object>> parseHints(JsonNode nodes,Set<String> childIds){
        var out=new ArrayList<Map<String,Object>>();
        if(!nodes.isArray()||nodes.size()>40)return out;
        for(var node:nodes){
            String id=node.path("evidenceId").asText();
            if(!childIds.contains(id))continue;
            try {
                var grade=Grade.valueOf(node.path("grade").asText());
                var scene=Scene.valueOf(node.path("scene").asText());
                if(grade!=Grade.RED&&scene!=Scene.SAFETY)out.add(Map.of("evidenceId",id,"grade",grade.name(),"scene",scene.name()));
            } catch(IllegalArgumentException ignored){ /* A malformed optional hint cannot invalidate the session report. */ }
        }
        return out;
    }
    static Map<String,Hint> storedHints(Object value){
        Map<String,Hint> hints=new HashMap<>();
        if(value instanceof List<?> list)for(Object item:list){
            if(!(item instanceof Map<?,?> h))continue;
            try{
                Grade grade=Grade.valueOf(Objects.toString(h.get("grade"),""));
                Scene scene=Scene.valueOf(Objects.toString(h.get("scene"),""));
                if(grade!=Grade.RED&&scene!=Scene.SAFETY)hints.put(Objects.toString(h.get("evidenceId"),""),new Hint(grade,scene));
            }catch(IllegalArgumentException ignored){ /* Old reports may have no calendar vocabulary. */ }
        }
        return hints;
    }
    private static Grade grade(String text,String preceding,String previousChild,Hint hint){
        if(text.matches("[嗯哦噢啊好对是行可的呀呢吗吧哈啦了，。？！!?\\s]{1,6}")||text.matches(".*(?:是什么|是什么意思|怎么读|有几个月)[？?。]?\\s*$"))return Grade.UNKNOWN;
        if(STORY.matcher(text).find()||REPORTED.matcher(text).find()
                ||((FICTION_PROMPT.matcher(preceding).find()||FICTION_PROMPT.matcher(previousChild).find())
                  &&!text.matches(".*(?:现实中|我自己的事|其实我今天).*")))return Grade.UNKNOWN;
        if(text.matches("^(?:那|请问)?你(?:会|觉得|喜欢|开心).*")||text.matches(".*(?:如果我|假如我|什么意思).*"))return Grade.UNKNOWN;
        String direct=NEGATED.matcher(text.replaceAll("(?:没有|没|不)(?:觉得)?不开心","").replaceAll("不(?:太|怎么)?开心","难过")).replaceAll("");
        if(hint!=null){
            if(NEGATED.matcher(text).find()&&!CONCERN.matcher(direct).find()&&!POSITIVE.matcher(direct).find())return Grade.UNKNOWN;
            return hint.grade();
        }
        if(!SELF.matcher(text).find()&&!ASK_CHILD.matcher(preceding).find())return Grade.UNKNOWN;
        if(CONCERN.matcher(direct).find())return Grade.ORANGE;
        return POSITIVE.matcher(direct).find()?Grade.GREEN:Grade.UNKNOWN;
    }
    static List<Segment> segments(List<Map<String,Object>> ordered,Map<String,Hint> hints){
        var byDay=new LinkedHashMap<LocalDate,Segment>();
        String preceding="",previousChild="";
        for(var e:ordered){
            String text=Objects.toString(e.get("correction"),Objects.toString(e.get("content"),"")).strip();
            if(text.isEmpty()||MonitorService.flag(e.get("excluded")))continue;
            if("CHILD".equals(e.get("role"))){
                String id=e.get("id").toString();
                var hint=hints.get(id);
                var grade="URGENT".equals(e.get("alert_level"))&&e.get("correction")==null?Grade.RED:grade(text,preceding,previousChild,hint);
                Scene scene=hint==null?Scene.OTHER:hint.scene();
                if(scene==Scene.OTHER)scene=Scene.in(text);
                if(scene==Scene.OTHER)scene=Scene.in(preceding);
                if(scene==Scene.OTHER)scene=Scene.in(previousChild);
                if(grade==Grade.RED&&scene==Scene.OTHER)scene=Scene.SAFETY;
                var at=MonitorService.instant(e.get("created_at")).atZone(ChildAgeStages.ZONE).toLocalDateTime();
                var candidate=new Segment(at.toLocalDate(),at,id,grade,scene);
                // Prefer the highest support priority, with the first best-grounded turn as the anchor.
                byDay.merge(candidate.day(),candidate,(a,b)->b.grade().ordinal()>a.grade().ordinal()
                    ||(b.grade()==a.grade()&&a.scene()==Scene.OTHER&&b.scene()!=Scene.OTHER)?b:a);
                previousChild=text;
            }
            preceding=text;
        }
        return List.copyOf(byDay.values());
    }
}
