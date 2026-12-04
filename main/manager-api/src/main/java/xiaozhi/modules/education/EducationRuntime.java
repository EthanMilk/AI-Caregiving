package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import xiaozhi.common.exception.RenException;

/** Called only through the server-secret filter; the device binding determines the child. */
@Service
@RequiredArgsConstructor
public class EducationRuntime {
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.device.service.ChildPrimaryDeviceService primaryDevices;
    private static final int OPEN_MIN_SPOKEN_CHARS = 4;
    private static final String COURSE_START = "(?:先)?(?:开始(?:今天的课程?|学习|上课)|今天学什么|继续学习|学习(?:拼音|英语|数学|语文|拼读))(?:吧|了|啊|呀)?";
    private static final String RIDDLE_START = "(?:请)?(?:猜谜语|猜个谜语|玩猜谜语|来个谜语|(?:给我|帮我)?出(?:一)?个谜语)(?:吧)?";
    private static final String PAUSE_RECORDING = "(?:先)?(?:停止|暂停)学习记录(?:吧|了)?";
    // Stateful activities and the dispatcher must agree on every entry alias.
    static boolean courseStart(String command){return command.matches(COURSE_START);}
    static boolean riddleStart(String command){return command.matches(RIDDLE_START);}
    private final EducationService data;
    private final EducationCatalog catalog;
    private final EducationAi ai;
    private final ObjectMapper json;
    private final EducationSpeech speech;
    private final EducationLookupContext lookupContext;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private WordLearning wordLearning;
    private Map<String,Object> device(Map<String,Object> body){
        String mac=EducationService.text(body,"mac",64).toLowerCase(Locale.ROOT);
        if(!mac.matches("[0-9a-f]{2}(?::[0-9a-f]{2}){5}"))throw new RenException("设备标识无效");
        if(primaryDevices!=null)primaryDevices.requireActive(mac);
        return data.one("SELECT c.id,c.family_id FROM ai_monitor_child c JOIN ai_device d ON d.agent_id=BINARY c.agent_id WHERE d.mac_address=? AND c.state<>'DELETED' LIMIT 1",mac);
    }
    private Map<String,Object> mode(Map<String,Object> body){
        if(!(body.get("mode") instanceof Map<?,?> m))return Map.of();
        Map<String,Object> value=new HashMap<>();for(var e:m.entrySet())if(e.getKey() instanceof String k)value.put(k,e.getValue());return value;
    }
    private Map<String,Object> response(String reply,Map<String,Object> mode,Map<String,Object> card){
        return Map.of("handled",true,"reply",reply,"mode",mode,"card",card,"recordInMonitoring",false);
    }
    static List<String> pages(String text){
        List<String> result=new ArrayList<>();String remaining=text;
        while(!remaining.isEmpty()){int end=Math.min(88,remaining.length());if(end<remaining.length()&&Character.isHighSurrogate(remaining.charAt(end-1)))end--;result.add(remaining.substring(0,end));remaining=remaining.substring(end);}
        return result.isEmpty()?List.of(""):result;
    }
    private Map<String,Object> card(String title,String text,String detail){
        Map<String,Object> c=new LinkedHashMap<>();c.put("id",EducationService.id());c.put("title",title);c.put("text",text);c.put("pages",pages(text));c.put("detail",detail);return c;
    }
    static List<String> lessonPages(String explanation,String question){
        String body=explanation.strip(),prompt=question.strip();
        if(prompt.isEmpty())return pages(body);
        // Teaching assistance already includes the current question in speech.
        // Give that question its own screen page instead of cutting into it at
        // the arbitrary end of the explanation's last 88-character page.
        if(body.endsWith(prompt)){
            body=body.substring(0,body.length()-prompt.length()).stripTrailing();
            body=body.replaceFirst("(?:这次只回答一个问题|问题)[：:]$","").stripTrailing();
        }
        List<String> result=new ArrayList<>();
        if(!body.isEmpty())result.addAll(pages(body));
        String labelled="问题："+prompt;
        if(labelled.getBytes(java.nio.charset.StandardCharsets.UTF_8).length<=400)result.add(labelled);
        else result.addAll(pages(labelled));
        // Preserve the old complete-content representation for an oversized
        // custom step; never silently remove explanation or question text.
        return result.size()<=8?result:pages(explanation+"\n"+question);
    }
    static boolean unclearSpokenNumericAnswer(com.fasterxml.jackson.databind.JsonNode step,String text,boolean explicitAnswer){
        if(!EducationService.numericAnswerExpected(step)||EducationService.numericAnswerForm(text))return false;
        // An explicit answer prefix must not turn a pronoun misrecognition
        // into a numeric submission. Keep real numeric phrases with units.
        return !explicitAnswer||!EducationService.normalizeAnswer(text).matches(".*[0-9十百千万亿〇两].*");
    }
    static boolean lessonHelp(String text){
        String command=LearningIntents.normalize(text);
        boolean shortSimple=command.matches("(?:再)?(?:讲|说|解释)简单(?:一点|点|一些|些)?(?:吧|了)?")
            ||command.matches("(?:再)?简单(?:一点|点|一些|些)(?:吧|了)?")
            ||(command.matches("简单(?:吧|了)?")&&text.strip().matches("^(?:请|帮我|帮我们|麻烦).*"));
        return shortSimple||text.matches(".*(?:为什么|怎么理解|没听懂|不明白|简单(?:一点|点)|举个例子|换个例子|给.*提示|解释|重讲|分步|拆.*步骤|我不会|不知道).*");
    }
    static boolean reconnectLessonControl(String command,String text){
        if(text.strip().matches("^(?:我的答案是|我回答的是|答案是).+"))return false;
        return command.matches("(?:请)?(?:下一题|下一步|继续|继续上课|下一课)(?:吧)?")
            ||text.matches(".*(?:重新回答|识别错了|听错了|评分|多少分|评语).*")||lessonHelp(text);
    }
    private Map<String,Object> lessonCard(String title,String explanation,String question,String detail){
        String text=question.isBlank()||explanation.stripTrailing().endsWith(question.strip())?explanation:explanation+"\n"+question;
        var display=card(title,text,detail);
        display.put("pages",lessonPages(explanation,question));return display;
    }
    private Map<String,Object> wordCard(Map<String,Object> entry){
        return EducationCards.word(entry,json,0,"overview");
    }
    private Map<String,Object> lookup(String child,String q,String contextKey){
        return lookupAt(child,q,contextKey,Map.of(),0,0,"overview");
    }
    private Map<String,Object> lookup(String child,String q,String contextKey,Map<String,Object> mode){
        boolean same=q.equals(mode.get("query"));
        return lookupAt(child,q,contextKey,mode,same?EducationService.number(mode.get("characterIndex")):0,
            same?EducationService.number(mode.get("readingIndex")):0,"overview");
    }
    private Map<String,Object> lookupAt(String child,String q,String contextKey,Map<String,Object> old,int characterIndex,int reading,String view){
        var entry=catalog.dictionaryForDevice(q,reading);q=entry.get("query").toString();if(wordLearning!=null)wordLearning.deviceLookup(child,entry);
        var display=EducationCards.word(entry,json,characterIndex,view);
        var next=new LinkedHashMap<String,Object>();
        if("lesson".equals(old.get("kind"))){
            next.putAll(old);
            // An explicit detour to another word keeps the course position,
            // but an unrecognized dictionary request is not a course answer.
            // Replaying the word embedded in the current lesson is unchanged.
            if(!q.equals(old.get("query")))next.put("dictionaryOverlay",true);
        }else next.put("kind","dictionary");
        if("read".equals(old.get("kind"))&&old.get("bookId") instanceof String)next.put("returnReading",Map.copyOf(old));
        else if(old.get("returnReading") instanceof Map<?,?> previous)next.put("returnReading",previous);
        next.put("query",q);next.put("characterIndex",display.getOrDefault("characterIndex",0));next.put("readingIndex",entry.getOrDefault("selectedReading",0));
        next.put("lastAudioKind","en".equals(entry.get("language"))?"word":"pinyin");next.remove("awaitingCharacter");next.remove("awaitingEnglish");next.remove("englishCandidate");
        lookupContext.rememberMode(contextKey,next);
        String meaning=Objects.toString(entry.get("meaningZh"),"");String reply;
        if("zh".equals(entry.get("language"))){
            int index=EducationService.number(display.get("characterIndex"));
            reply=q+"。"+(meaning.startsWith("暂无")?"这个词还没有整理好的中文短释义，可在后台查看来源资料。":meaning);
            int count=q.codePointCount(0,q.length());
            reply+=Boolean.TRUE.equals(display.get("canStroke"))?(count==1?"屏幕正在展示笔顺，可以说听拼音。":
                "屏幕显示第"+(index+1)+"个字，可以说"+(index+1<count?"下一个字":"上一个字")+"或听拼音。"):
                "当前字暂缺笔顺，可查看拼音和释义。";
            if(view.equals("pinyin"))reply=((Map<?,?>)display.get("pinyinDiagram")).isEmpty()?"当前字暂缺拼音资料，先展示已有的字词信息。":"请看当前字的拼音组成和声调，再听完整读音。";
            if(Boolean.TRUE.equals(entry.get("multipleReadings")))reply+="有不同读音，可以说选第二种读音。";
        }else{
            reply=meaning.startsWith("暂无")?"这个词暂无整理好的中文释义。":"意思是"+meaning+"。";
        }
        var out=new LinkedHashMap<>(response(reply,next,display));out.put("dictionary",entry);
        if("en".equals(entry.get("language")))out.put("pronunciation",pronunciation(q,"word",entry));
        else if(view.equals("pinyin")){
            var diagram=(Map<?,?>)display.get("pinyinDiagram");
            if(Boolean.TRUE.equals(display.get("canPinyinAudio"))){
                out.put("pronunciation",Map.of("word",diagram.get("key"),"kind","pinyin","knownWord",true));
                if(display.get("pinyinAudioExample") instanceof String example)out.put("reply","听「"+example+"」里的轻声，留意最后一个音节。");
            }
            else out.put("reply",reply+"这个读音暂缺独立录音，不会用其他声调代替。");
        }
        return out;
    }
    private Map<String,Object> englishLookup(String child,String word,String contextKey,Map<String,Object> mode,String audioKind){
        word=EducationWords.lookupKey(word);
        var found=new LinkedHashMap<>(lookup(child,word,contextKey,mode));
        if(audioKind!=null){
            if(!"word".equals(audioKind)&&!EducationWords.valid(word)){
                found.put("reply","这个词可以听完整发音，暂未提供分步拼写或拼读示范。");
                audioKind="word";
            }
            var entry=(Map<?,?>)found.get("dictionary");
            ((Map<String,Object>)found.get("card")).put("englishMode",audioKind);
            found.put("pronunciation",pronunciation(word,audioKind,entry));
            var next=new LinkedHashMap<String,Object>((Map<String,Object>)found.get("mode"));next.put("lastAudioKind",audioKind);found.put("mode",next);lookupContext.rememberMode(contextKey,next);
        }return found;
    }
    private Map<String,Object> dictionaryControl(String child,String text,String key,Map<String,Object> mode){
        String q=Objects.toString(mode.get("query"),"");
        // Resolve the control verb before the spelling parser can interpret “看” as a queried character.
        if(LearningIntents.normalize(text).matches("(?:请)?(?:帮我)?(?:看|看看|看一下)(?:这个字的?)?笔顺(?:吧|过程图)?")){
            if(q.isEmpty())return response("请先告诉我想看哪个字的笔顺。",mode,Map.of());
            if(EducationWords.lookupValid(q))return response("请先查一个汉字，再查看笔顺过程图。",mode,Map.of());
            var word=EducationCards.word(catalog.dictionaryForDevice(q,EducationService.number(mode.get("readingIndex"))),json,EducationService.number(mode.get("characterIndex")),"steps");
            word.put("strokeView","steps");
            return response("屏幕会显示每一笔完成后的字形，最后一笔用不同颜色标出。笔画多时会自动分页。",mode,word);
        }
        boolean next=LearningIntents.action("nextCharacter",text),previous=LearningIntents.action("previousCharacter",text);
        Integer character=LearningIntents.index("characterNumber",text),reading=LearningIntents.index("readingNumber",text);
        boolean pinyin=LearningIntents.action("pinyin",text)||LearningIntents.action("pinyinDiagram",text);
        boolean resume=LearningIntents.action("resume",text),replay=LearningIntents.action("replay",text);
        if(Set.of("继续","重播","再听").contains(LearningIntents.normalize(text))&&!"dictionary".equals(mode.get("kind")))return null;
        if(!next&&!previous&&character==null&&reading==null&&!pinyin&&!resume&&!replay)return null;
        if(q.isEmpty())return response("请先告诉我想查哪个字或单词。",mode,Map.of());
        int index=EducationService.number(mode.get("characterIndex")),read=EducationService.number(mode.get("readingIndex"));
        if(EducationWords.lookupValid(q)){
            if(next||previous||character!=null||reading!=null||pinyin)return response("当前是英文词，可以说听拼写、听拼读，或查一个汉字。",mode,wordCard(catalog.dictionaryForDevice(q)));
            String kind=text.contains("拼读")?"phonics":text.contains("拼写")?"spell":text.contains("发音")?"word":Objects.toString(mode.get("lastAudioKind"),"word");
            if(!Set.of("word","spell","phonics").contains(kind))kind="word";
            var out=englishLookup(child,q,key,mode,kind);
            out.put("resumeDemonstration",resume);out.put("replayDemonstration",replay);return out;
        }
        var entry=catalog.dictionaryForDevice(q,read);
        if(!(entry.get("characters") instanceof List<?> characters))return response("请先重新查一个字或单词。",mode,Map.of());
        int total=characters.size();
        if(next)index++;if(previous)index--;if(character!=null)index=character-1;
        if(index<0||index>=total)return response("这个词共有"+total+"个字，请说范围内的序号。",mode,EducationCards.word(entry,json,EducationService.number(mode.get("characterIndex")),"overview"));
        if(reading!=null){
            if(reading<1||reading>((List<?>)entry.get("readings")).size())return response("请按当前列出的读音序号选择。",mode,EducationCards.word(entry,json,index,"pinyin"));
            read=reading-1;pinyin=true;
        }
        var out=lookupAt(child,q,key,mode,index,read,pinyin||resume||replay?"pinyin":"overview");
        if(next||previous||character!=null){
            var display=(Map<String,Object>)out.get("card");var diagram=(Map<?,?>)display.get("pinyinDiagram");
            out.put("reply",q+"中的第"+(index+1)+"个字已显示，请按词语中的读音学习。");
            if(Boolean.TRUE.equals(display.get("canPinyinAudio"))){
                out.put("pronunciation",Map.of("word",diagram.get("key"),"kind","pinyin","knownWord",true));
                if(display.get("pinyinAudioExample") instanceof String example)out.put("reply","听「"+example+"」里的轻声，留意最后一个音节。");
            }
        }
        out.put("resumeDemonstration",resume);out.put("replayDemonstration",replay);return out;
    }
    private Map<String,Object> pronunciation(String word,String kind,Map<?,?> entry){
        boolean known=catalog.knownEnglishWord(word)||(entry.get("arpabet") instanceof List<?> phones&&!phones.isEmpty())
            ||(entry.get("definitions") instanceof JsonNode definitions&&definitions.isArray()&&!definitions.isEmpty());
        return Map.of("word",word.toLowerCase(Locale.ROOT),"kind",kind,"url","word".equals(kind)?Objects.toString(entry.get("audioUrl"),""):"","knownWord",known);
    }
    private Map<String,Object> pendingEnglish(Map<String,Object> mode,String contextKey){
        lookupContext.remember(contextKey,null);
        var pending=new LinkedHashMap<>(mode);pending.putIfAbsent("kind","dictionary");
        pending.remove("query");pending.remove("awaitingCharacter");pending.remove("englishCandidate");pending.put("awaitingEnglish",true);
        return pending;
    }
    private String englishCandidateLabel(String word){
        String meaning=Objects.toString(catalog.dictionaryForDevice(word).get("meaningZh"),"");
        return meaning.isBlank()||meaning.startsWith("暂无")?word+"这个词":"表示"+meaning+"的"+word;
    }
    private Map<String,Object> lessonMode(Map<String,Object> run){
        // Chinese lessons, including short riddle answers, retain Chinese
        // decoding. English lessons keep their multilingual recognition.
        String subject=run.get("subject")==null?catalog.lesson(run.get("lesson_id").toString()).path("subject").asText():run.get("subject").toString();
        return new LinkedHashMap<>(Map.of("kind","lesson","runId",run.get("id"),
            "stepIndex",run.get("cursor_index"),"asrLanguage","英语".equals(subject)?"auto":"zh",
            "answerMinChars",run.get("step") instanceof Map<?,?> step?
                ("OPEN".equals(step.get("kind"))?OPEN_MIN_SPOKEN_CHARS:step.get("hint") instanceof String?2:0):0));
    }
    private Map<String,Object> lesson(String child,String runId,String contextKey){
        var run=data.run(child,runId);
        if("COMPLETED".equals(run.get("status")))return response("这节课已经完成。你的作答已保存，AI建议评分会在后台更新。可以说开始今天的课程，学习下一节，也可以先休息。",Map.of(),card(run.get("title").toString(),"本节作答已保存，可在后台查看评分与复习。","课程完成"));
        Map<String,Object> step=(Map<String,Object>)run.get("step");
        var display=lessonCard(step.get("title").toString(),step.get("text").toString(),step.get("question").toString(),"第"+(EducationService.number(run.get("cursor_index"))+1)+"步 / "+run.get("stepCount"));
        display.put("runId",runId);display.put("stepIndex",EducationService.number(run.get("cursor_index")));
        Map<String,Object> continuing=lessonMode(run);
        if(step.get("lookup") instanceof String word&&!word.isBlank()){
            var entry=catalog.dictionaryForDevice(word,EducationService.number(step.getOrDefault("reading",0)));var wc=wordCard(entry);for(var field:wc.entrySet())if(!Set.of("id","title","text","pages","detail","autoCloseMs").contains(field.getKey()))display.put(field.getKey(),field.getValue());if(wc.containsKey("medians"))display.put("medians",wc.get("medians"));display.put("word",word);display.put("pinyin",wc.get("pinyin"));display.put("asciiPinyin",wc.get("asciiPinyin"));if(wc.containsKey("phonics"))display.put("phonics",wc.get("phonics"));
            continuing.put("readingIndex",entry.getOrDefault("selectedReading",0));continuing.put("wordGoal",step.getOrDefault("wordGoal","meaning"));
            continuing.put("query",word);lookupContext.remember(contextKey,word);
            if("en".equals(entry.get("language"))){display.put("language","en");display.put("meaningZh",entry.get("meaningZh"));display.put("englishLesson",true);}
        }
        return response(step.get("text")+" "+step.get("question"),continuing,display);
    }
    private Map<String,Object> reviewFromDevice(String child,String mac,String contextKey,int grade){
        if(data.hasDailyFlow()) {
            var started=data.startDaily(child,null,mac,true);
            if(started!=null)return lesson(child,started.get("id").toString(),contextKey);
            String notice="今天安排的复习已完成、正在等待评分，或尚未到复习时间。可以说开始学习，继续今天的其他任务。";
            return response(notice,Map.of(),card("今日复习",notice,"复习结果与下次日期会在后台自动更新"));
        }
        var review=data.dueDeviceReview(child);
        if(review==null){
            var future=data.nextDeviceReview(child);
            String reply="今天还没有到期的复习。";
            Object value=future==null?null:future.get("due_at");
            java.time.LocalDateTime due=value instanceof java.sql.Timestamp stamp?stamp.toLocalDateTime():
                value instanceof java.time.LocalDateTime local?local:null;
            if(due!=null)
                reply+="下一次复习安排在"+due.format(java.time.format.DateTimeFormatter.ofPattern("uuuu年M月d日"))+"。";
            reply+="可以先学习课程，或查一个字词后说复习这个字。";
            return response(reply,Map.of(),card("今日复习",reply,"按当前年龄段的学习记录安排"));
        }
        String lesson;
        if("LESSON".equals(review.get("item_type"))){
            lesson=review.get("item_key").toString();
            catalog.suitable(lesson,grade);
        }else if("WORD".equals(review.get("item_type"))&&wordLearning!=null){
            Map<String,Object> target;
            try{
                target=review.get("target_json") instanceof String raw&&!raw.isBlank()
                    ? json.readValue(raw,Map.class):Map.of("query",review.get("item_key"),"goal","meaning");
            }catch(Exception invalid){throw new RenException("这项复习资料暂时不完整，请家长在学习中心检查。");}
            lesson=((Map<?,?>)wordLearning.create(child,target)).get("lessonId").toString();
        }else throw new RenException("这项复习资料暂时不可用，请家长在学习中心检查。");
        var run=data.startOrResumeDeviceLesson(child,mac,lesson);
        // Starting a practice is not evidence of mastery. Existing answers,
        // grading and guardian review keep ownership of the spaced schedule.
        return lesson(child,run.get("id").toString(),contextKey);
    }
    private String chooseLesson(String child,int grade){
        var p=data.profile(child);if(p.get("active_plan_id")!=null){
            var plan=data.activePlan(child,p.get("active_plan_id"),data.currentAgeStage(child));
            if(plan==null)throw new RenException("学习计划已暂停或到期，请家长检查计划");
            if (plan.get("next_lesson_id") instanceof String next) return next;
            throw new RenException("这份计划里的课程已经完成，可以复习或由家长发布新计划");
        }
        return catalog.lessons(grade).getFirst().get("id").toString();
    }

    private record Story(String title,String opening,String choice1,String choice2,
                         String ending1,String ending2,String clue1,String clue2,String explanation1,String explanation2) {}

    private static final List<Story> STORIES = List.of(
        new Story("小松鼠的借书卡", "我是图书馆的小松鼠。我的借书卡不见了！",
            "查看书桌","询问管理员",
            "小松鼠说：书桌上有一本刚读过的书。我们翻到折角，借书卡果然夹在那里。",
            "小松鼠说：管理员在失物篮找到一张卡，让我先说出自己的名字。核对后我领回了卡。",
            "折角|刚读过的书|夹在书里","管理员|失物篮|核对",
            "书页的折角提醒了小松鼠上次读到哪里，卡夹在书里。",
            "管理员检查了失物篮，核对信息后才把卡交给小松鼠。"),
        new Story("校园广播的误会", "我是校园广播站的小周。一条比赛取消的消息正到处传，但我只看到半张截图。",
            "查看原始通知","询问负责老师",
            "小周找到原始通知，发现取消的是彩排，正式比赛照常。她在广播里补上完整的时间表。",
            "负责老师说，暴雨只影响操场彩排。小周确认了比赛安排，再请同学帮忙更正消息。",
            "彩排|原始通知|时间表","负责老师|暴雨|更正|确认",
            "原始通知区分了彩排和正式比赛，完整上下文可以纠正误会。",
            "向负责老师核实消息后再广播，可以减少把猜测当事实传播。"),
        new Story("社区展览的两种方案", "我是社区展览的志愿者小林。我们希望更多邻居来参观，但预算只够执行一个宣传方案。",
            "先做小范围试验","先问不常来的人",
            "小林在两个相近时段分别发纸质海报和线上通知，并注明样本有限，再用到场反馈调整方案。",
            "小林问了几位不常参观的邻居，发现晚班结束太迟比缺少宣传更关键，于是先尝试延长开放时间。",
            "试验|样本|反馈|到场","晚班|开放时间|不常参观",
            "小范围试验可以帮助比较两个方案，有限的样本还需要后续反馈。",
            "问到实际障碍后，团队才发现调整开放时间可能比扩大宣传有效。")
    );

    private Map<String,Object> interactiveStory(String command,Map<String,Object> mode,String child,
                                                 String ageStage,int grade,boolean acoustic){
        boolean start=LearningIntents.action("storyStart",command);
        if(!start&&!"story".equals(mode.get("kind")))return null;
        if((start&&command.contains("角色扮演"))||(!start&&"roleplay".equals(mode.get("subkind"))))
            return EducationRoleplay.turn(command,mode,child,ageStage,grade,start);
        if(!start&&(!child.equals(mode.get("childId"))||!ageStage.equals(mode.get("ageStage"))))
            return response("刚才的故事已结束。可以说开始互动故事。",Map.of(),Map.of());
        if(command.matches("(?:先)?(?:结束故事|退出故事|退出角色扮演|不玩了)(?:吧)?"))
            return response("我们先把故事停在这里。",Map.of(),Map.of());
        int band=grade<=6?0:grade<=9?1:2;
        var story=STORIES.get(band);
        if(!start&&!Objects.equals(mode.get("storyBand"),band))
            return response("学习年级已更新。可以重新说开始互动故事。",Map.of(),Map.of());
        var storyMode=new LinkedHashMap<String,Object>(Map.of("kind","story","childId",child,"ageStage",ageStage,"storyBand",band));
        String title=story.title();
        if(start||command.matches("(?:请)?(?:再讲一遍|重复选项|重听选项)(?:吧)?")){
            String choices="一、"+story.choice1()+"\n二、"+story.choice2();
            String opening=story.opening()+"你想先"+story.choice1()+"，还是"+story.choice2()+"？可以说选一或选二。";
            return response(opening,storyMode,card(title,story.opening()+"\n"+choices,"请说选一或选二"));
        }
        Object prior=mode.get("branch");
        // These homophones are a retelling cue only inside a chosen story
        // branch. Preserve ordinary math/text input and the original ASR text.
        if(acoustic&&prior instanceof Integer branch&&(branch==1||branch==2))
            command=command.replaceFirst("^我的复数是","我的复述是")
                .replaceFirst("^我来(?:复数|附述)","我来复述");
        if(prior instanceof Integer branch&&(branch==1||branch==2)&&command.matches("(?:我来复述|我的复述是|复述一下).*")){
            String retelling=command.replaceFirst("^(?:我来复述|我的复述是|复述一下)[，,:： ]*","");
            if(retelling.isBlank())return response("可以用一句话来讲，例如说「我的复述是」，后面接上你记得的内容。",mode,Map.of());
            boolean recognized=Arrays.stream((branch==1?story.clue1():story.clue2()).split("\\|")).anyMatch(retelling::contains);
            String feedback=(recognized?"你提到了这条路线里的线索。":"可以回想角色先做了什么，再说说他找到了什么。")
                +(branch==1?story.explanation1():story.explanation2());
            return response(feedback,Map.of(),card(title,feedback,"复述反馈"));
        }
        int branch;
        int ordinal=storyOrdinalChoice(command);
        if(ordinal==1||command.equals(story.choice1())||command.equals("先"+story.choice1()))branch=1;
        else if(ordinal==2||command.equals(story.choice2())||command.equals("先"+story.choice2()))branch=2;
        else return null;
        storyMode.put("branch",branch);
        String ending=branch==1?story.ending1():story.ending2();
        return response(ending+"想复述时，可以在同一句里说「我的复述是」，再接上你记得的内容。",storyMode,card(title,ending,"可复述或继续聊天"));
    }
    static int storyOrdinalChoice(String command){
        if(command.matches("(?:我)?(?:选(?:择)?(?:第)?[一1](?:个|项)?|第[一1](?:个|项))(?:吧|呀|啊)?"))return 1;
        if(command.matches("(?:我)?(?:选(?:择)?(?:第)?[二2](?:个|项)?|第[二2](?:个|项))(?:吧|呀|啊)?"))return 2;
        return 0;
    }
    static String riddleLesson(int grade){
        if(grade<0||grade>12)throw new RenException("请先核对学习年级");
        return grade==0?"preschool-riddles":grade<=6?"primary-riddles":grade<=9?"junior-riddles":"high-riddles";
    }
    private Map<String,Object> reading(String child,String bookId,Integer index){
        return reading(child,bookId,index,null);
    }
    private Map<String,Object> reading(String child,String bookId,Integer index,Map<String,Object> expected){
        return reading(child,bookId,index,expected,0,false);
    }
    private Map<String,Object> reading(String child,String bookId,Integer index,Map<String,Object> expected,int screen,boolean restart){
        var page=data.read(child,bookId,null);
        if(expected!=null&&!currentReading(child,page,expected))
            return response("阅读位置已更新。请说继续阅读，我会从最新位置读。",Map.of(),Map.of());
        if(index!=null){
            int count=EducationService.number(page.get("count"));
            if(index<0||index>=count){
                boolean end=index>=count;
                return readingNotice(child,bookId,page,expected==null?Map.of():expected,
                    end ? (Boolean.TRUE.equals(page.get("completed")) ? "这本书已经读完了。" : "已经到最后一段了。")
                    +"可以重读最后一段、从头读，或返回书架。" : "现在已经是第一段。");
            }
            page=data.read(child,bookId,index);
            if(expected!=null&&!page.get("revision").equals(expected.get("revision")))
                return response("阅读位置已更新。请说继续阅读。",Map.of(),Map.of());
        }
        var position=Map.of("childId",child,"bookId",bookId,"ageStage",page.get("ageStage"),
            "index",page.get("index"),"revision",page.get("revision"),
            "last",EducationService.number(page.get("index"))+1==EducationService.number(page.get("count")),
            "restart",restart);
        var mode=new HashMap<String,Object>(position);mode.put("kind","read");
        var readingCard=readingCard(page.get("title").toString(),page.get("text").toString(),
            "第"+(EducationService.number(page.get("index"))+1)+"段 / "+page.get("count"));
        var screens=(List<?>)readingCard.get("pages");
        if(screen<0||screen>=screens.size())
            return response(screen<0?"已经是本段第一屏。":"已经是本段最后一屏。可以说下一段。",expected==null?mode:expected,Map.of());
        readingCard.put("startScreen",screen);
        mode.put("screen",screen);
        var result=new LinkedHashMap<>(response(page.get("text").toString(),mode,readingCard));
        result.put("readingAccess",position);
        result.put("readingPosition",position);
        return result;
    }
    private static boolean currentReading(String child,Map<String,Object> page,Map<?,?> mode){
        return child.equals(mode.get("childId"))&&page.get("ageStage").equals(mode.get("ageStage"))
            &&EducationService.expectedReaderRevision(mode.get("revision"))==EducationService.expectedReaderRevision(page.get("revision"));
    }
    private Map<String,Object> readingNotice(String child,String book,Map<String,Object> page,
                                             Map<String,Object> mode,String text){
        var result=new LinkedHashMap<>(response(text,mode,card(
            Boolean.TRUE.equals(page.get("completed"))?"已读完":"阅读进度",text,page.get("title").toString())));
        // A progress notice still belongs to this protected book. It must not
        // advance its bookmark or stop the live reading-access check.
        result.put("readingAccess",Map.of("childId",child,"bookId",book,"ageStage",page.get("ageStage")));
        return result;
    }
    private Map<String,Object> resumeReading(String child,String bookId,Map<?,?> paused){
        var latest=data.read(child,bookId,null);
        if(paused!=null&&currentReading(child,latest,paused)&&!"阅读讲解".equals(paused.get("view")))
            return reading(child,bookId,EducationService.number(paused.get("index")),Map.of(
                "childId",child,"ageStage",latest.get("ageStage"),"revision",latest.get("revision")),
                EducationService.number(paused.get("screen")),false);
        if(Boolean.TRUE.equals(latest.get("completed"))){
            var mode=new LinkedHashMap<>(latest);
            mode.keySet().retainAll(Set.of("ageStage","revision","index"));
            mode.put("kind","read");mode.put("childId",child);mode.put("bookId",bookId);
            return readingNotice(child,bookId,latest,mode,"这本书已经读完了。可以重读最后一段、从头读，或返回书架。");
        }
        return reading(child,bookId,null);
    }
    private Map<String,Object> readingScreen(String child,String book,int index,Map<String,Object> mode,int delta){
        var page=data.read(child,book,index);
        if(!currentReading(child,page,mode))
            return response("阅读位置已更新。请说继续阅读，我会从最新位置读。",Map.of(),Map.of());
        var card=readingCard(page.get("title").toString(),page.get("text").toString(),
            "第"+(index+1)+"段 / "+page.get("count"));
        int screen=EducationService.number(mode.get("screen"))+delta;
        if(screen<0||screen>=((List<?>)card.get("pages")).size())
            return response(screen<0?"已经是本段第一屏。":"已经是本段最后一屏。可以说下一段。",mode,Map.of());
        card.put("startScreen",screen);
        var next=new LinkedHashMap<>(mode);
        next.put("screen",screen);
        var result=new LinkedHashMap<>(response("",next,card));
        result.put("silent",true);
        result.put("readingAccess",Map.of("childId",child,"bookId",book,"ageStage",page.get("ageStage")));
        return result;
    }
    private Map<String,Object> readingCard(String title,String text,String detail){
        var result=card(title,text,detail);
        var pages=new ArrayList<String>();
        int start=0;
        while(start<text.length()){
            int capacity=8-pages.size();
            int max=Math.max(72,(text.length()-start+capacity-1)/capacity);
            int end=Math.min(start+max,text.length());
            if(end<text.length()){
                if(Character.isHighSurrogate(text.charAt(end-1)))end--;
                int earliest=Math.max(start+26,text.length()-100*(capacity-1)-1);
                for(int i=end-1;i>=earliest;i--){
                    if("。！？；，、.!?;\n ".indexOf(text.charAt(i))>=0){end=i+1;break;}
                }
            }
            pages.add(text.substring(start,end));start=end;
        }
        result.put("pages",pages);
        result.put("reading",true);
        return result;
    }
    private Map<String,Object> shelfPage(String child,List<Map<String,Object>> books,int group){
        if(books.isEmpty())return response("当前书架还没有可读的书，可以请家长先上架一本。",Map.of(),Map.of());
        int count=(books.size()+2)/3;
        int page=Math.max(0,Math.min(group,count-1));
        int start=page*3;
        var choices=books.subList(start,Math.min(start+3,books.size()));
        var ids=choices.stream().map(book->book.get("id").toString()).toList();
        var lines=new ArrayList<String>();
        for(int i=0;i<choices.size();i++)lines.add((start+i+1)+". "+choices.get(i).get("title"));
        String meta="第 "+(page+1)+"/"+count+" 组 · 共 "+books.size()+" 本";
        String boundary=group<0?"已经是第一组。":group>=count?"已经是最后一组。":"";
        String listing=String.join("\n",lines.stream().map(line->line.length()<=28?line:
            line.substring(0,Character.isHighSurrogate(line.charAt(26))?26:27)+"…").toList());
        var card=card("阅读书架",listing,meta);
        return response(boundary+meta+"。"+String.join("；",lines)+"。可以说书名或序号"+(count>1?"，也可以切换上一组或下一组":"")+"。",
            Map.of("kind","library","bookIds",ids,"group",page,"childId",child,"ageStage",data.currentAgeStage(child)),
            card);
    }
    Map<String,Object> readingAccess(Map<String,Object> body){
        var owner=device(body);
        return Map.of("allowed",owner!=null&&owner.get("id").equals(body.get("childId"))&&
            data.readingAllowed(owner.get("id").toString(),EducationService.text(body,"bookId",64),EducationService.text(body,"ageStage",20)));
    }
    Map<String,Object> readingPosition(Map<String,Object> body){
        if(!Boolean.TRUE.equals(readingAccess(body).get("allowed")))return Map.of("saved",false);
        return data.saveReadingPosition(body.get("childId").toString(),body.get("bookId").toString(),body);
    }
    private static String bookTitle(String text){
        return java.text.Normalizer.normalize(text,java.text.Normalizer.Form.NFKC)
            .replaceAll("[《》“”\"‘’\\s]","").toLowerCase(Locale.ROOT);
    }
    private String untone(int character){
        return catalog.localCharacterPronunciation(Character.toString(character)).stream().findFirst()
            .map(value->java.text.Normalizer.normalize(value,java.text.Normalizer.Form.NFD).replaceAll("[\\p{M}1-5]",""))
            .orElse("");
    }
    private int titleDistance(String spoken,String title){
        int[] left=spoken.codePoints().toArray(),right=title.codePoints().toArray();
        if(left.length!=right.length||left.length<3)return Integer.MAX_VALUE;
        int distance=0,exact=0;
        for(int i=0;i<left.length;i++){
            if(left[i]==right[i]){exact++;continue;}
            String syllable=untone(left[i]);
            distance+=!syllable.isEmpty()&&syllable.equals(untone(right[i]))?1:2;
            if(distance>3)return Integer.MAX_VALUE;
        }
        return exact>=Math.max(2,left.length-2)?distance:Integer.MAX_VALUE;
    }
    public Object turn(Map<String,Object> body){
        var owner=device(body);if(owner==null)return Map.of("handled",false);
        String child=owner.get("id").toString(),text=EducationService.text(body,"text",1000).strip();var mode=mode(body);
        // ASR punctuation is not part of a navigation command. Keep the
        // original text for answers and grading instead of rewriting it.
        String command=LearningIntents.normalize(text);
        if(command.matches("(?:我)?(?:先|暂时|现在)?(?:不要|不用|别|不想|不必|不需要)(?:再|先)?(?:"
            +COURSE_START+"|"+PAUSE_RECORDING+"|开始(?:今天的)?复习)"))return response("",mode,Map.of());
        var reading=LearningIntents.reading(text);
        String readAction=reading.action();
        if("cancelledTitle".equals(readAction)&&"book-confirm".equals(mode.get("kind")))
            return response("请说书名，或说打开书架。",Map.of(),Map.of());
        if("cancelled".equals(readAction)||("cancelledTitle".equals(readAction)&&
                (Set.of("read","library").contains(Objects.toString(mode.get("kind"),""))||text.contains("《"))))
            return response("",mode,Map.of());
        if(command.matches("(?:请)?(?:先)?(?:退出笔顺|退出字典|关闭笔顺|返回表情|回到表情|恢复表情|返回聊天|不看笔顺了)(?:吧|了)?"))return response("回到表情页面。想继续看时可以说重播笔顺。",Map.of(),Map.of());
        if(xiaozhi.modules.monitor.MonitorPolicy.deviceAction(text)!=null || text.matches(".*(?:停止记录|暂停记录).*"))return Map.of("handled",false);
        if(text.matches("(?:请)?(?:关机|待机|待机吧|关机吧|请关机吧|再见|结束聊天)[。！!]?"))return Map.of("handled",false,"clear",true);
        var p=data.one("SELECT * FROM ai_edu_profile WHERE child_id=?",child);
        if(command.matches(PAUSE_RECORDING)){data.pauseFromDevice(child);return response("已暂停学习记录。想重新开启时，请家长在学习中心确认设置。",Map.of(),Map.of());}
        if(p==null||!EducationService.flag(p.get("enabled"))||!EducationService.flag(p.get("cloud_consent")))return response("学习功能还没有开启，请家长在学习中心选择年级并确认学习设置。",Map.of(),Map.of());
        String contextKey=child+"|"+body.get("mac").toString().toLowerCase(Locale.ROOT)+"|"+p.get("revision")+"|"+p.get("updated_at");
        String recent=lookupContext.recent(contextKey);
        String requestedAudio=EnglishSpeech.audioKind(text);
        String requestedDiagram=EnglishSpeech.diagramKind(text);
        if(mode.isEmpty()&&recent!=null&&(command.matches("(?:请)?(?:帮我)?(?:看|看看|看一下)(?:这个字的?)?笔顺(?:吧|过程图)?")||command.matches("(?:看)?(?:笔顺过程图|笔画过程图|重播笔顺|再看笔顺|分步笔顺|逐笔示意|加入复习|听单词发音|听拼写|听拼读)")
            ||requestedAudio!=null||requestedDiagram!=null||LearningIntents.action("nextCharacter",text)||LearningIntents.action("previousCharacter",text)
            ||LearningIntents.index("characterNumber",text)!=null||LearningIntents.index("readingNumber",text)!=null
            ||(LearningIntents.action("resume",text)&&!command.equals("继续"))||(LearningIntents.action("replay",text)&&!Set.of("重播","再听").contains(command))||LearningIntents.action("pinyin",text)||LearningIntents.action("pinyinDiagram",text)))mode=lookupContext.recentMode(contextKey);
        int grade=EducationService.number(p.get("grade"));String kind=Objects.toString(mode.get("kind"),"");
        try{
            if(LearningIntents.action("reviewResume",text)){
                var resumed=data.resumeDeviceReview(child,body.get("mac").toString());
                if(resumed!=null)return lesson(child,resumed.get("id").toString(),contextKey);
                String notice="没有可继续的当前复习，可以说开始复习查看今天的安排。";
                return response(notice,Map.of(),card("继续复习",notice,"仅恢复已有复习，不创建新任务"));
            }
            if(LearningIntents.action("reviewStart",text))
                return reviewFromDevice(child,body.get("mac").toString(),contextKey,grade);
            if("story".equals(kind)||command.contains("角色扮演")||command.contains("互动故事")){
                var story=interactiveStory(command,mode,child,data.currentAgeStage(child),grade,"AUDIO".equals(body.get("source")));
                if(story!=null)return story;
            }
            var navigation=dictionaryControl(child,text,contextKey,mode);
            if(navigation!=null)return navigation;
            if(EducationService.flag(mode.get("awaitingEnglish"))&&command.matches("[a-zA-Z](?:[ -]+[a-zA-Z]){1,31}")){
                String spelled=command.replaceAll("[ -]","").toLowerCase(Locale.ROOT);
                if(!Boolean.TRUE.equals(body.get("englishUncertain")))return lookup(child,spelled,contextKey,mode);
                if(catalog.knownEnglishWord(spelled)){
                    var pending=pendingEnglish(mode,contextKey);pending.put("englishCandidate",spelled);
                    return response("我听到你拼的是"+spelled+"，要查这个词吗？请说是的确认。",pending,
                        card("确认英文拼写",String.join("，",EducationWords.spelling(spelled)),"等待确认，不先替你选词"));
                }
            }
            if("AUDIO".equals(body.get("source"))&&Boolean.TRUE.equals(body.get("englishUncertain"))){
                String rawWord=command.toLowerCase(Locale.ROOT);
                boolean known=EducationWords.valid(rawWord)&&!rawWord.contains(" ")&&catalog.knownEnglishWord(rawWord);
                Object proposed=body.get("englishCandidate");
                boolean candidate=proposed instanceof Map<?,?> c&&c.get("word") instanceof String word
                    &&catalog.knownEnglishWord(word)&&EnglishSpeech.validCandidateConfidence(c);
                boolean same=candidate&&rawWord.equals(((Map<?,?>)proposed).get("word"));
                if(!"lesson".equals(kind)&&known&&!candidate&&!EducationWords.single(rawWord)){
                    var pending=pendingEnglish(mode,contextKey);pending.put("englishCandidate",rawWord);
                    return response("你是想查"+rawWord+"这个词吗？请说是的确认，也可以按字母拼出。",pending,
                        card("确认英文单词",rawWord,"等待确认，不先替你选词"));
                }
                if("lesson".equals(kind)||(!candidate&&!known)||(candidate&&known&&!same)){
                    var waiting="lesson".equals(kind)?mode:pendingEnglish(mode,contextKey);
                    return response("这个英文单词我还没听清，请再说一次，也可以把字母一个个拼出来。",waiting,
                        card("请再说一下英文单词","可以重新说单词，或把字母一个个拼出来。","慢慢说就好，也可以先拼字母"));
                }
            }
            var meaningQuestion=EnglishSpeech.meaningQuestion(text);
            boolean englishContext=EducationWords.valid(Objects.toString(mode.getOrDefault("query",recent),""))||EducationService.flag(mode.get("awaitingEnglish"));
            if(meaningQuestion!=null&&(meaningQuestion.explicitEnglish()||englishContext)){
                String word=catalog.englishForMeaning(meaningQuestion.meaning());
                if(word!=null){
                    var found=new LinkedHashMap<>(englishLookup(child,word,contextKey,mode,meaningQuestion.audioKind()));
                    found.put("inputText","英文词义理解："+meaningQuestion.meaning()+" → "+word);return found;
                }
                // An unresolved new lookup must not replay the previous glyph.
                var pending=pendingEnglish(mode,contextKey);
                return response("还不能确定这个中文词对应哪个英文单词。请说英文单词，或按字母拼出，我再展示拼写和拼读图。",pending,
                    card("想查哪个英文单词","请说英文单词，或按字母拼出。","等待英文单词"));
            }
            if(EducationService.flag(mode.get("awaitingEnglish"))&&(requestedAudio!=null||requestedDiagram!=null))
                return response("请先告诉我想查的英文单词，或确认刚才的候选，再听拼写和拼读。",mode,card("确认英文单词","先确认想查的单词，再听拼写和拼读。","等待英文单词"));
            if(requestedDiagram!=null){
                String q=Objects.toString(mode.getOrDefault("query",recent),"");
                if(q.isEmpty())return response("想看哪个汉字或英文单词的图示？告诉我字词后，我会展示。",mode,card("想看哪个字词","请先告诉我想查的汉字或英文单词。","等待查词"));
                var found=new LinkedHashMap<>(lookup(child,q,contextKey,mode));var display=(Map<String,Object>)found.get("card");
                if("en".equals(display.get("language"))&&Set.of("spell","phonics").contains(requestedDiagram))display.put("englishMode",requestedDiagram);
                if("zh".equals(display.get("language"))&&"steps".equals(requestedDiagram))display.put("strokeView","steps");
                found.put("reply","屏幕已准备好最近查过的"+q+"的图示。"+("en".equals(display.get("language"))?"可以说听拼写或听拼读。":"可以看逐笔书写和笔顺过程。"));return found;
            }
            var namedWord=java.util.regex.Pattern.compile("^(?:英文)?(?:单词)?([a-zA-Z][a-zA-Z'’-]{0,63})[，, ]*([\\u4e00-\\u9fff]{1,6})$")
                .matcher(command.replaceFirst("(?:这个)?单词$",""));
            if(!"lesson".equals(kind)&&namedWord.matches()){
                String word=namedWord.group(1).toLowerCase(Locale.ROOT);
                if(catalog.teachingEnglish(word)&&word.equals(catalog.englishForMeaning(namedWord.group(2))))
                    return lookup(child,word,contextKey,mode);
            }
            var naturalEnglish=EnglishSpeech.resolve(text);
            if(naturalEnglish!=null){
                return englishLookup(child,naturalEnglish.word(),contextKey,mode,naturalEnglish.audioKind());
            }
            if(EducationService.flag(mode.get("awaitingEnglish"))&&command.toLowerCase(Locale.ROOT).matches("不是|不是的|不对|查错了|换一个|no|nope")){
                var waiting=new LinkedHashMap<>(mode);waiting.remove("englishCandidate");
                return response("请按字母拼出你想查的单词。",waiting,card("确认英文单词","请按字母拼出单词，例如 C A T。","等待英文拼写"));
            }
            if(EducationService.flag(mode.get("awaitingEnglish"))&&mode.get("englishCandidate") instanceof String candidate&&catalog.knownEnglishWord(candidate)
                &&EnglishSpeech.confirms(command,candidate)){
                var confirmed=new LinkedHashMap<>(lookup(child,candidate,contextKey,mode));confirmed.put("inputText","英文确认："+candidate);return confirmed;
            }
            if(EducationService.flag(mode.get("awaitingEnglish"))&&EnglishSpeech.confirms(command,""))
                return response("还没有确定候选单词，请先说想查的英文单词，或按字母拼出。",mode,card("想查哪个单词","请说英文单词，或按字母拼出。","等待英文单词"));
            if(!"lesson".equals(kind)&&(EnglishSpeech.ambiguousShortWord(command)||EnglishSpeech.explicitLookupCue(text))&&"AUDIO".equals(body.get("source"))
                &&body.get("englishCandidate") instanceof Map<?,?> candidate&&candidate.get("word") instanceof String word&&catalog.knownEnglishWord(word)
                &&EnglishSpeech.validCandidateConfidence(candidate)){
                if(EnglishSpeech.automaticLookupAllowed(candidate)){
                    var verified=new LinkedHashMap<>(lookup(child,word,contextKey,mode));
                    verified.put("inputText","英文识别："+word+"（双模型核对，原转写："+text+"）");return verified;
                }
                var waiting=pendingEnglish(mode,contextKey);waiting.put("englishCandidate",word);
                var proposed=new LinkedHashMap<>(response("你是想查"+englishCandidateLabel(word)+"吗？说是的确认，或重新说想查的单词。",waiting,
                    card("确认英文单词",word+"\n说“是的”确认，或重新说单词。","英文候选待确认")));
                proposed.put("inputText",text+"（英文候选："+word+"，待确认）");return proposed;
            }
            if(LearningIntents.action("englishDictionaryEntry",text)){
                var waiting=pendingEnglish(mode,contextKey);
                return response("想查哪个英文单词？可以直接说单词，或按字母拼出来。",waiting,
                    card("想查哪个英文单词","请说英文单词，或按字母拼出。","等待英文单词"));
            }
            if(EducationService.flag(mode.get("awaitingEnglish"))&&command.matches("[a-zA-Z](?:[a-zA-Z -]{0,30}[a-zA-Z])?")){
                String spelling=command.replaceAll("[ -]","");
                var combined=java.util.regex.Pattern.compile("^([A-Z](?:[ -]*[A-Z]){1,31})[ -]*([a-z][a-z'’-]{1,63})$").matcher(command);
                if(combined.matches()&&catalog.knownEnglishWord(combined.group(1).replaceAll("[ -]","").toLowerCase(Locale.ROOT))){
                    String word=combined.group(1).replaceAll("[ -]","").toLowerCase(Locale.ROOT);
                    var waiting=new LinkedHashMap<>(mode);waiting.put("englishCandidate",word);
                    return response("你拼出的字母是"+String.join("，",word.toUpperCase(Locale.ROOT).split(""))+"，是想查"+word+"这个词吗？说是的确认，或重新说英文单词。",waiting,
                        card("确认拼写",combined.group(1)+" → "+word+"\n说“是的”确认，或重新说单词。","拼写和单词待核对"));
                }
                if(EducationWords.valid(spelling))return lookup(child,spelling,contextKey,mode);
            }
            if(!"lesson".equals(kind)&&EducationWords.valid(command)&&!command.contains(" ")&&!EnglishSpeech.englishChatWord(command)
                &&catalog.knownEnglishWord(command.toLowerCase(Locale.ROOT)))
                return lookup(child,command.toLowerCase(Locale.ROOT),contextKey,mode);
            englishContext=EducationService.flag(mode.get("awaitingEnglish"))||("dictionary".equals(kind)&&EducationWords.valid(Objects.toString(mode.get("query"),"")));
            if(englishContext){
                var meaning=java.util.regex.Pattern.compile("^(?:我说的是|我是说|看看|看|是)?([\\u4e00-\\u9fff]{1,6})(?:的英文)?$").matcher(command);
                if(meaning.matches()){
                    String word=catalog.englishForMeaning(meaning.group(1));
                    if(word!=null){var found=new LinkedHashMap<>(lookup(child,word,contextKey,mode));found.put("inputText","词义理解："+word+"（"+meaning.group(1)+"）");return found;}
                }
            }
            String activeQuery=mode.get("query") instanceof String q?q:recent;
            String current=activeQuery!=null&&activeQuery.matches("[\\u4e00-\\u9fff]+")?activeQuery.substring(0,1):null;
            var question=speech.resolve(command,current,EducationService.flag(mode.get("awaitingCharacter")));
            if(question!=null){
                if(question.clarification()!=null){
                    var waiting=new LinkedHashMap<>(mode);waiting.putIfAbsent("kind","dictionary");waiting.remove("query");waiting.remove("awaitingEnglish");waiting.remove("englishCandidate");waiting.put("awaitingCharacter",true);lookupContext.remember(contextKey,null);
                    return response(question.clarification(),waiting,card("确认汉字",question.clarification(),"同音字待确认，不替你选"));
                }
                var found=new LinkedHashMap<>(lookupAt(child,question.character(),contextKey,mode,0,0,command.matches(".*(?:拼音|声母|韵母|声调|怎么读).*")?"pinyin":"overview"));
                if(question.usedContext()){found.put("reply","按最近查过的"+question.character()+"字来展示。"+found.get("reply"));found.put("inputText","查字理解："+question.character()+"（按最近查字）");}
                return found;
            }
            if("exit".equals(readAction)||text.matches(".*(?:退出学习|结束学习|返回聊天).*" )
                ||command.matches("(?:请)?(?:(?:先)?(?:暂停学习|停止学习)|先休息(?:一下)?)(?:吧|了)?"))return response("先停在这里。学习和阅读进度已保留，想继续时再告诉我。",Map.of(),Map.of());
            if(text.matches(".*(?:加入复习|收藏单词|收藏这个字).*")){
                if(!"dictionary".equals(kind))throw new RenException("请先查一个字词，再加入复习");String q=EducationService.text(mode,"query",64);if(wordLearning!=null)wordLearning.saveReviewDevice(child,Map.of("query",q,"reading",EducationService.number(mode.get("readingIndex")),"goal",mode.getOrDefault("wordGoal","meaning")));else data.review(child,"WORD",q,q);return response("已经加入复习。下次可以在学习中心找到它。",mode,wordCard(catalog.dictionaryForDevice(q)));
            }
            if(wordLearning!=null&&"dictionary".equals(kind)&&command.matches("(?:请)?(?:开始|练习|复习).*(?:练习|这个词|这个字|拼写|拼读|拼音|笔画)(?:吧)?")){
                String goal=command.contains("拼写")?"spell":command.contains("拼读")?"phonics":command.contains("拼音")?"pinyin":command.contains("笔画")?"stroke":"meaning";var created=(Map<?,?>)wordLearning.create(child,Map.of("query",mode.get("query"),"reading",EducationService.number(mode.get("readingIndex")),"goal",goal));var run=(Map<?,?>)data.start(child,created.get("lessonId").toString(),body.get("mac").toString());return lesson(child,run.get("id").toString(),contextKey);
            }
            if(text.matches(".*(?:笔顺过程图|笔画过程图|分步笔顺|逐笔示意).*")){
                String query=EducationService.text(mode,"query",64);var word=EducationCards.word(catalog.dictionaryForDevice(query,EducationService.number(mode.get("readingIndex"))),json,EducationService.number(mode.get("characterIndex")),"steps");
                if(!"zh".equals(word.get("language")))throw new RenException("请先查一个汉字，再查看笔顺过程图");word.put("strokeView","steps");
                return response("屏幕会显示每一笔完成后的字形，最后一笔用不同颜色标出。笔画多时会自动分页。",mode,word);
            }
            if(text.matches(".*(?:重播笔顺|再看笔顺).*")){
                if(!mode.containsKey("query"))throw new RenException("请先告诉我想看哪个字的笔顺");return lookup(child,EducationService.text(mode,"query",64),contextKey,mode);
            }
            if(Set.of("dictionary","lesson").contains(kind)&&requestedAudio!=null){
                String q=Objects.toString(mode.getOrDefault("query",recent),"");
                if(q.isEmpty())throw new RenException("请先查一个字或英文单词");
                if(!EducationWords.lookupValid(q))return lookupAt(child,q,contextKey,mode,EducationService.number(mode.get("characterIndex")),EducationService.number(mode.get("readingIndex")),"pinyin");
                String part=requestedAudio;
                return englishLookup(child,q,contextKey,mode,part);
            }
            var englishQuestion=java.util.regex.Pattern.compile("^(?:请)?(?:(?:英文)?(?:单词|字母))?([a-zA-Z][a-zA-Z'’-]{0,63})(?:的?(?:怎么|如何))?(拼写|拼读|发音|读|拼)[。！？?!]?$" ).matcher(text);
            if(englishQuestion.matches()){
                String q=englishQuestion.group(1);var found=new LinkedHashMap<>(lookup(child,q,contextKey,mode));
                String part=switch(englishQuestion.group(2)){case "拼写","拼"->"spell";case "拼读"->"phonics";default->"word";};
                var entry=(Map<?,?>)found.get("dictionary");((Map<String,Object>)found.get("card")).put("englishMode",part);found.put("pronunciation",pronunciation(q,part,entry));return found;
            }
            var lookup=java.util.regex.Pattern.compile("^(?:请)?(?:帮我)?(?:查一下|查查|查字|查词|查询|查)(?:汉字|(?:英文)?(?:单词|字母)|词语)?[：: ]?(.{1,64}?)(?:的笔顺|怎么读|怎么写|怎么拼|是什么意思)?[。！？?]?$|^([a-zA-Z][a-zA-Z'’-]{0,63})(?:怎么拼|怎么读)[。！？?]?$").matcher(command);
            if(lookup.matches()){
                String query=lookup.group(1)!=null?lookup.group(1):lookup.group(2);
                if(command.matches("^(?:请)?(?:帮我)?(?:查一下|查查|查词|查询|查)(?:英文)?(?:单词|字母).*" )&&!EducationWords.lookupValid(query)){
                    var waiting=card("确认英文单词","请按字母拼出单词，例如 C A T。","等待英文拼写");waiting.put("autoCloseMs",20000);
                    var waitingMode=pendingEnglish(mode,contextKey);
                    if("AUDIO".equals(body.get("source"))&&body.get("englishCandidate") instanceof Map<?,?> candidate&&candidate.get("word") instanceof String word&&catalog.knownEnglishWord(word)
                        &&EnglishSpeech.validCandidateConfidence(candidate)){
                        if(EnglishSpeech.automaticLookupAllowed(candidate)){
                            var verified=new LinkedHashMap<>(lookup(child,word,contextKey,mode));
                            verified.put("inputText","英文识别："+word+"（双模型核对，原转写："+text+"）");return verified;
                        }
                        String meaning=Objects.toString(catalog.dictionaryForDevice(word).get("meaningZh"),"");
                        waitingMode.put("englishCandidate",word);waiting.put("pages",pages("你要查 "+word+(meaning.isBlank()||meaning.startsWith("暂无")?"":"（"+meaning+"）")+"吗？\n说“是的”确认，或按字母拼出。"));
                        var proposed=new LinkedHashMap<>(response("你是想查"+englishCandidateLabel(word)+"吗？可以说是的确认，也可以按字母拼出来。",waitingMode,waiting));
                        proposed.put("inputText",text+"（英文候选："+word+"，待确认）");return proposed;
                    }
                    return response("我听到的是“"+query+"”，还不能确定英文单词。可以直接再说一次英文单词，或按字母拼出来，也可以在学习中心输入。",waitingMode,waiting);
                }
                return lookup(child,query,contextKey,mode);
            }
            if("resume".equals(readAction)||("read".equals(kind)&&command.equals("继续"))){
                if("dictionary".equals(kind)&&mode.get("returnReading") instanceof Map<?,?> back&&child.equals(back.get("childId"))){
                    String lastOpen=Objects.toString(back.get("bookId"),"");
                    if(data.readingAllowed(child,lastOpen,data.currentAgeStage(child)))return resumeReading(child,lastOpen,back);
                }
                if(Set.of("read","read-paused").contains(kind)){
                    String currentBook=Objects.toString(mode.get("bookId"),"");
                    if(child.equals(mode.get("childId"))&&data.readingAllowed(child,currentBook,data.currentAgeStage(child)))
                        return resumeReading(child,currentBook,"read-paused".equals(kind)||Boolean.TRUE.equals(body.get("interrupted"))?mode:null);
                }
                String lastBook=data.recentBook(child);
                if(lastBook==null)return response("这次还没有可续读的书，可以先问我书架上有什么书。",Map.of(),Map.of());
                return resumeReading(child,lastBook,null);
            }
            if("shelf".equals(readAction))return shelfPage(child,data.booksForDevice(child),0);
            if(Set.of("nextGroup","previousGroup").contains(readAction)||
                ("library".equals(kind)&&Set.of("nextPage","previousPage").contains(readAction))){
                int group="library".equals(kind)&&child.equals(mode.get("childId"))&&
                    data.currentAgeStage(child).equals(mode.get("ageStage"))?EducationService.number(mode.get("group")):0;
                int delta="library".equals(kind)?(readAction.startsWith("next")?1:-1):0;
                return shelfPage(child,data.booksForDevice(child),group+delta);
            }
            if("pause".equals(readAction)){
                var paused=new LinkedHashMap<String,Object>();
                if("read".equals(kind)||"read-paused".equals(kind)){paused.putAll(mode);paused.put("kind","read-paused");}
                return response("先暂停在这里。想继续时，可以说继续阅读。",paused,Map.of());
            }
            if("rejectBook".equals(readAction)&&!Set.of("book-confirm","book-options").contains(kind))
                return response("先不读这本书。","library".equals(kind)?mode:Map.of(),Map.of());
            if(riddleStart(command)){
                var run=data.startOrResumeDeviceLesson(child,body.get("mac").toString(),riddleLesson(grade));
                return lesson(child,run.get("id").toString(),contextKey);
            }
            if(courseStart(command)){
                String mac=body.get("mac").toString();
                if(text.contains("继续学习")){
                    var old=data.resumeDeviceLesson(child,mac,null);
                    if(old!=null)return lesson(child,old.get("id").toString(),contextKey);
                }
                if(data.hasDailyFlow()&&!text.matches(".*(?:拼音|拼读|学习数学|学习语文|学习英语).*")) {
                    var daily=data.startDaily(child,null,mac,false);
                    if(daily!=null)return lesson(child,daily.get("id").toString(),contextKey);
                    String notice="今天安排的任务已完成或正在等待评分。可以先休息，也可以直接说学习数学、语文或英语。";
                    return response(notice,Map.of(),card("今日学习",notice,"学习记录已保存"));
                }
                String lesson=null;
                if(text.contains("拼音"))lesson="primary-pinyin";else if(text.contains("拼读"))lesson="primary-phonics";
                else for(String subject:List.of("数学","语文","英语"))if(text.contains("学习"+subject)){
                    var candidates=catalog.lessons(grade).stream().filter(item->subject.equals(item.get("subject"))).toList();
                    if(!candidates.isEmpty())lesson=candidates.stream()
                        .filter(item->item.get("id").toString().startsWith("graded-"+grade+"-"))
                        .findFirst().orElse(candidates.getFirst()).get("id").toString();
                    break;
                }
                if(lesson==null)lesson=chooseLesson(child,grade);
                var run=data.startOrResumeDeviceLesson(child,mac,lesson);
                return lesson(child,run.get("id").toString(),contextKey);
            }
            if("lesson".equals(kind)&&!LearningIntents.readingCommand(text)){
                if(text.matches(".*(?:先聊聊天|我想聊天|先不学了|讲.{0,8}故事|陪我聊聊|今天.{0,8}(?:开心|难过|生气)).*"))return Map.of("handled",false,"pauseEducation",true);
                String runId=EducationService.text(mode,"runId",32);data.assertVoiceRun(child,runId,body.get("mac").toString());var run=data.run(child,runId);
                if(EducationService.flag(mode.get("reconnectedLesson"))){
                    if(EducationService.number(run.get("grade"))!=grade||!Objects.equals(run.get("plan_id"),p.get("active_plan_id")))
                        return response("学习年级或计划已更新，请说开始学习，再确认当前题目。",Map.of(),Map.of());
                    if("COMPLETED".equals(run.get("status")))return lesson(child,runId,contextKey);
                    if(!"ACTIVE".equals(run.get("status")))return response("课程进度已保留，请说继续学习，再确认当前题目。",Map.of(),Map.of());
                    mode.clear();mode.putAll(lessonMode(run));
                    if(!reconnectLessonControl(command,text)){
                        var refreshed=new LinkedHashMap<>(lesson(child,runId,contextKey));
                        refreshed.put("reply","连接已恢复，先确认当前题目。"+refreshed.get("reply"));
                        return refreshed;
                    }
                }
                if(command.matches("(?:请)?(?:下一题|下一步|继续|继续上课|下一课)(?:吧)?")){data.advance(child,runId);return lesson(child,runId,contextKey);}
                if(text.matches(".*(?:重新回答|识别错了|听错了).*")){
                    var revising=lessonMode(run);revising.put("revise",true);
                    var currentStep=data.lessonForRun(child,runId).path("steps").get(EducationService.number(run.get("cursor_index")));
                    String retryQuestion=currentStep==null?"请把这一题的回答重新说一遍。":currentStep.path("text").asText();
                    return response("请把这一题的回答重新说一遍。",revising,
                        lessonCard("重新回答",retryQuestion,currentStep==null?"":currentStep.path("question").asText(),"等待修正回答 · 说完后保存"));
                }
                boolean spokenAnswer="AUDIO".equals(body.get("source"));
                boolean explicitAnswer=text.strip().matches("^(?:我的答案是|我回答的是|答案是).+");
                if(spokenAnswer&&EducationService.flag(mode.get("dictionaryOverlay"))&&!explicitAnswer){
                    String hint="现在正在查词。可以再说一次查词要求；回到课程说继续学习，回答课程问题可以说我的答案是，再接上回答。";
                    return response(hint,mode,card("正在查词",hint,"课程进度保留，未提交答案"));
                }
                var step=data.lessonForRun(child,runId).path("steps").get(EducationService.number(run.get("cursor_index")));
                if(step==null)throw new RenException("这节课已经结束，请开始下一节或复习");
                if(step.path("hint").isTextual()&&command.matches("(?:请)?(?:给我)?(?:提示|提示一下|给个提示|给点提示)(?:吧)?")){
                    String hint=step.path("hint").asText();
                    return response(hint,mode,card(step.path("title").asText(),hint,"谜语提示"));
                }
                if(!explicitAnswer&&lessonHelp(text)){
                    var teaching=data.teach(child,runId,text,EducationService.text(body,"eventId",64));
                    String explained=teaching.get("text").toString();
                    return response(explained,mode,lessonCard(step.path("title").asText(),explained,step.path("question").asText(),"学习讲解 · 当前题目保留"));
                }
                if(text.matches(".*(?:评分|多少分|评语).*")){
                    var answer=(Map<String,Object>)run.get("answer");if(answer==null)throw new RenException("请先回答当前问题");
                    if("REVIEW_REQUIRED".equals(answer.get("ai_status")))return response("这题的参考核对和模型建议不一致，已经标记让监护成员复核。可以先继续下一题。",mode,Map.of());
                    return response("DONE".equals(answer.get("ai_status"))?"这题的AI建议评分是"+answer.get("ai_score")+"分。"+answer.get("ai_feedback"):"你的回答已保存，AI建议评分还在处理中，可以先继续学习。",mode,Map.of());
                }
                Map<String,Object> answer;
                if(spokenAnswer&&unclearSpokenNumericAnswer(step,text,explicitAnswer))
                    return response("这道题请说出你的数值答案。也可以先说“我的答案是”，再接上回答。",mode,
                        lessonCard("等待你的答案","请说出数值答案，或说“我的答案是”再接上回答。",step.path("question").asText(),"当前回答尚未保存"));
                if(spokenAnswer&&!explicitAnswer&&"OPEN".equals(step.path("kind").asText())
                    &&LearningIntents.normalize(text).replaceAll("[\\s，,。.!！?？]","").length()<OPEN_MIN_SPOKEN_CHARS)
                    return response("可以说得完整一点，解释你的想法，或举一个例子。",mode,
                        card("说说你的想法","可以先说“我的答案是”，再解释你的想法或举例。","当前回答尚未保存"));
                if(spokenAnswer&&!explicitAnswer&&!EducationService.flag(mode.get("revise"))&&run.get("answer") instanceof Map<?,?> saved
                    &&!LearningIntents.normalize(text).equals(LearningIntents.normalize(Objects.toString(saved.get("content"),""))))
                    return response("这题已有保存的回答。如果要替换它，请说重新回答。",lessonMode(run),
                        card("已保存的回答",Objects.toString(saved.get("content"),""),"原回答保留 · 说重新回答后再修改"));
                if(EducationService.flag(mode.get("revise"))||(spokenAnswer&&explicitAnswer&&run.get("answer")!=null))
                    answer=data.reviseVoice(child,runId,text);
                else answer=(Map<String,Object>)data.answer(child,runId,Map.of("eventId",EducationService.text(body,"eventId",64),"content",text,"stepIndex",EducationService.number(mode.get("stepIndex"))),"AUDIO".equals(body.get("source"))?"AUDIO":"TEXT");
                boolean correct=answer.get("rule_score")!=null&&EducationService.number(answer.get("rule_score"))==100;
                String feedback=correct?"和这题的参考答案一致。":"会结合这道题的依据在后台评估。";
                if(step.path("hint").isTextual()){
                    feedback=correct?"猜对了。":"再想想，也可以说提示一下，再说重新回答。";
                }
                return response("我听到的是："+answer.get("content")+"。"+feedback+"如果识别不对，可以说重新回答。准备好后说下一题。",lessonMode(run),card("回答已保存",answer.get("content").toString(),"语音转写可纠正 · AI评分稍后更新"));
            }
            if("read".equals(kind)){
                String book=EducationService.text(mode,"bookId",64);int index=EducationService.number(mode.get("index"));
                if(Set.of("finished","explain","readingQuestion").contains(readAction)&&
                    !currentReading(child,data.read(child,book,null),mode))
                    return response("阅读位置已更新。请说继续阅读，我会从最新位置读。",Map.of(),Map.of());
                if(Set.of("finished","replayLast").contains(readAction)){
                    var currentPage=data.read(child,book,null);
                    int last=EducationService.number(currentPage.get("count"))-1;
                    if("replayLast".equals(readAction))return reading(child,book,last,mode);
                    return readingNotice(child,book,currentPage,mode,Boolean.TRUE.equals(currentPage.get("completed"))
                        ?"这本书已经读完了。可以重读最后一段、从头读，或返回书架。"
                        :"这本书还没有标记读完。可以继续阅读。");
                }
                if(Set.of("explain","readingQuestion").contains(readAction)){
                    var explanation = data.explainReading(child, book, index, text);
                    var citation = (Map<?, ?>) explanation.get("citation");
                    String source = "《" + citation.get("title") + "》第" + (index + 1) + "段";
                    if (explanation.get("reference") instanceof Map<?, ?> reference) {
                        source += "，另参考第" + (EducationService.number(reference.get("index")) + 1) + "段";
                    }
                    String answer = explanation.get("answer").toString();
                    String spoken="出处是"+source+"。"+answer;
                    var explained=new LinkedHashMap<>(mode);explained.put("view","阅读讲解");
                    var result=new LinkedHashMap<>(response(spoken,explained,readingCard("阅读讲解",spoken,source)));
                    result.put("readingAccess",Map.of("childId",child,"bookId",book,"ageStage",data.currentAgeStage(child)));
                    return result;
                }
                if("previous".equals(readAction))return reading(child,book,index-1,mode);
                if("next".equals(readAction))return reading(child,book,index+1,mode);
                if(Set.of("nextPage","previousPage","nextScreen","previousScreen").contains(readAction))
                    return "阅读讲解".equals(mode.get("view"))?
                        response("讲解会跟着语音自动翻屏。想回到原文，可以说重读这一段。",mode,Map.of()):
                        readingScreen(child,book,index,mode,readAction.startsWith("next")?1:-1);
                if("replay".equals(readAction))return reading(child,book,index,mode);
                if("restart".equals(readAction))return reading(child,book,0,mode,0,true);
            }
            if(Set.of("book-confirm","book-options").contains(kind)){
                if("rejectBook".equals(readAction)||command.matches("(?:不是|不对|不要|算了|取消)(?:这本|吧)?"))
                    return response("请说书名，或说打开书架。",Map.of(),Map.of());
                if("book-confirm".equals(kind)&&command.matches("(?:是|是的|对|对的|没错|就这本|确认)(?:呀|啊)?")){
                    String candidate=EducationService.text(mode,"bookId",64);
                    if(!child.equals(mode.get("childId"))||!data.currentAgeStage(child).equals(mode.get("ageStage"))||
                       Boolean.FALSE.equals(mode.get("promptReady"))||
                       !(mode.get("expires") instanceof Number expires)||expires.longValue()<System.currentTimeMillis()||
                       !data.readingAllowed(child,candidate,data.currentAgeStage(child)))
                        return response("刚才的选书确认已经失效，请重新说书名或打开书架。",Map.of(),Map.of());
                    boolean restart=Boolean.TRUE.equals(mode.get("restart"));
                    return reading(child,candidate,restart?0:null,null,0,restart);
                }
            }
            if(Set.of("library","book-confirm","book-options").contains(kind)||Set.of("title","restartTitle","ordinal","shelfSelect").contains(readAction)){
                var books=data.booksForDevice(child);
                if(Set.of("ordinal","shelfSelect").contains(readAction)){
                    boolean combined="shelfSelect".equals(readAction);
                    boolean listedContext=Set.of("library","book-options").contains(kind)&&child.equals(mode.get("childId"))&&data.currentAgeStage(child).equals(mode.get("ageStage"));
                    if(!combined&&!listedContext)return shelfPage(child,books,0);
                    var number=LearningIntents.ordinal(reading.target());
                    int group=combined||"book-options".equals(kind)?0:EducationService.number(mode.get("group"));
                    var listed=combined?books.stream().map(book->book.get("id")).toList():
                        mode.get("bookIds") instanceof List<?> offered?offered:List.of();
                    int at=number==null?-1:number-1-group*3;
                    if(at<0||at>=listed.size())return response("这一组没有这个序号。可以切换书单或说书名。",combined?Map.of():mode,Map.of());
                    var id=listed.get(at);
                    if(books.stream().noneMatch(book->book.get("id").equals(id)))
                        throw new RenException("这本书现在不在你的书架上，可以重新查看书架。");
                    boolean restartOption=!combined&&"book-options".equals(kind)&&Boolean.TRUE.equals(mode.get("restart"));
                    return reading(child,id.toString(),restartOption?0:null,null,0,restartOption);
                }
                boolean restart="restartTitle".equals(readAction);
                String spoken="title".equals(readAction)||restart?reading.target():command;
                String rawTitle=bookTitle(spoken);
                String title=books.stream().anyMatch(book->bookTitle(book.get("title").toString()).equals(rawTitle))
                    ?rawTitle:bookTitle(spoken.replaceFirst("(?:给我听|吧|吗|呢)$",""));
                var matches=books.stream().filter(book->bookTitle(book.get("title").toString()).equals(title)).toList();
                if(matches.isEmpty())matches=books.stream().filter(book->bookTitle(book.get("title").toString()+book.getOrDefault("author","")).equals(rawTitle)).toList();
                if(matches.size()==1)return reading(child,matches.getFirst().get("id").toString(),restart?0:null,null,0,restart);
                if(matches.size()>1){
                    var choices=matches.stream().limit(5).toList();
                    var lines=new ArrayList<String>();
                    for(int i=0;i<choices.size();i++)lines.add("第"+(i+1)+"本 "+choices.get(i).getOrDefault("author","")+"（"+choices.get(i).get("paragraph_count")+"段）");
                    String options=String.join("；",lines);
                    return response("书架上有同名资料："+options+"。可以直接说序号。",Map.of("kind","book-options",
                        "bookIds",choices.stream().map(book->book.get("id")).toList(),"childId",child,"ageStage",data.currentAgeStage(child),
                        "restart",restart),card("同名书籍",options,"请按候选序号选择"));
                }
                if("AUDIO".equals(body.get("source"))){
                    String candidate=title.startsWith("给")&&"library".equals(kind)?title.substring(1):title;
                    var scores=books.stream().map(book->Map.entry(book,titleDistance(candidate,bookTitle(book.get("title").toString()))))
                        .filter(entry->entry.getValue()<=3).sorted(Map.Entry.comparingByValue()).toList();
                    if(!scores.isEmpty()&&(scores.size()==1||scores.get(0).getValue()<scores.get(1).getValue())){
                        var book=scores.getFirst().getKey();
                        String prompt="你想读《"+book.get("title")+"》吗？是的话说“是的”。";
                        return response(prompt,Map.of("kind","book-confirm","bookId",book.get("id"),"childId",child,
                            "ageStage",data.currentAgeStage(child),"expires",System.currentTimeMillis()+20000L,"restart",restart),readingCard("确认书名",prompt,"确认后打开"));
                    }
                }
                if(Set.of("library","book-confirm","lesson").contains(kind)||command.contains("《"))
                    return response("请说出书架里的完整书名，或先打开书架按序号选择。","book-confirm".equals(kind)?Map.of():mode,Map.of());
            }
            if(Set.of("next","previous","nextPage","previousPage","nextScreen","previousScreen","replay","replayLast","restart","finished","explain").contains(readAction))
                return response("请先从书架选一本书，或说继续阅读。",mode,Map.of());
            return Map.of("handled",false);
        }catch(RenException e){
            if(LearningIntents.action("reviewStart",text)||LearningIntents.action("reviewResume",text))
                return response(e.getMsg(),mode,card("复习提示",e.getMsg(),"当前复习尚未开始"));
            if(courseStart(command))
                return response(e.getMsg(),Map.of(),card("课程提示",e.getMsg(),"请查看课程安排"));
            return response(e.getMsg(),mode,Map.of());
        }
        catch(Exception e){return response("这次学习讲解暂时没有完成，进度已保留。可以重读当前内容，或稍后再试。",mode,Map.of());}
    }
    public void displayed(Map<String,Object> body){
        var c=device(body);if(c==null)return;String child=c.get("id").toString();String run=EducationService.text(body,"runId",32);
        data.assertVoiceRun(child,run,body.get("mac").toString());data.markDisplayed(child,run,EducationService.number(body.get("stepIndex")));
    }
}
