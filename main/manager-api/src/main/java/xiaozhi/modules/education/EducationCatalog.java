package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.*;
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.time.Duration;
import java.util.*;
import java.util.zip.GZIPInputStream;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** Local, versioned curriculum and licensed dictionaries. Never fetch arbitrary URLs. */
@Component
public class EducationCatalog {
    private final ObjectMapper json;
    private final JsonNode root;
    private final JsonNode characters;
    private final JsonNode classroomReadings;
    private final JsonNode englishVariants;
    private final Map<String,JsonNode> shards = new LinkedHashMap<>(8,.75f,true);
    private final Map<String,JsonNode> onlineCache = new LinkedHashMap<>(128,.75f,true);
    private final Map<String,Long> onlineMisses = new LinkedHashMap<>(128,.75f,true);
    private volatile Map<String,List<String>> pronunciationIndex;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private EducationAudio audio;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private DictionaryLibrary dictionaryLibrary;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private CommonsEnglishAudio commonsAudio;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private WordLessonRepository wordLessons;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private EducationCourseLibrary courseLibrary;
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
    public EducationCatalog(ObjectMapper json) throws IOException {
        this.json=json; root=read("catalog.json",false);
        classroomReadings=read("school-hanzi-readings.json",false);
        englishVariants=read("english-reading-variants.json",false);
        var preschool=read("preschool-curriculum.json",false);
        for(String section:List.of("lessons","books"))
            for(var item:preschool.path(section))((com.fasterxml.jackson.databind.node.ArrayNode)root.path(section)).add(item);
        var base=(com.fasterxml.jackson.databind.node.ObjectNode)read("characters.json.gz",true);
        read("standard-hanzi-additions.json",false).fields().forEachRemaining(entry->{
            if(!base.has(entry.getKey()))base.set(entry.getKey(),entry.getValue());
        });
        characters=base;
        var curriculum=read("graded-curriculum.json",false);
        var lessons=(com.fasterxml.jackson.databind.node.ArrayNode)root.path("lessons");
        for(var grade:curriculum.path("grades"))for(String subject:List.of("math","chinese","english")){
            int year=grade.path("grade").asInt();var material=grade.path(subject);
            var lesson=json.createObjectNode();lesson.put("id","graded-"+year+"-"+subject);
            lesson.put("title",year+"年级 · "+material.get(0).asText());lesson.put("subject",switch(subject){case "math"->"数学";case "chinese"->"语文";default->"英语";});
            lesson.put("minGrade",year);lesson.put("maxGrade",year);lesson.put("minutes",6);
            lesson.put("source",curriculum.path("source").asText());lesson.put("offline",true);
            lesson.put("level",year<=6?"PRIMARY":year<=9?"JUNIOR":"SENIOR");
            var steps=lesson.putArray("steps");var exact=steps.addObject();
            exact.put("simple","先看这个例子。"+material.get(1).asText());exact.put("hint","先找出问题中的对象，再回看例子中的关系。");exact.put("scaffold","第一步，回看例子："+material.get(1).asText()+" 第二步，找到问题要问什么："+material.get(2).asText()+" 第三步，只回答这个问题。");exact.put("example",material.get(1).asText());
            exact.put("title","理解与核对");exact.put("text",material.get(1).asText());exact.put("question",material.get(2).asText());
            exact.set("accepted",material.get(3));exact.put("kind","EXACT");exact.put("rubric","");exact.put("requiredText","");exact.putNull("lookup");
            var open=steps.addObject();open.put("title","用自己的话表达");open.put("text","可以回看刚才的例子，用自己的话解释。遇到困难可以说讲简单一点，或先休息。");
            open.put("simple","先用一句话说说刚才的例子，再尝试换一个数字或对象。");open.put("hint","可以先说我学到的是，再接上一个自己的例子。");open.put("scaffold","第一步，复述原例子。第二步，说出其中的关键关系。第三步，用同样的关系举例。");open.put("example",material.get(1).asText());
            open.put("question","请说说你怎样理解刚才的知识，并尝试举一个新例子。");open.put("kind","OPEN");open.putArray("accepted");open.put("requiredText","");open.putNull("lookup");
            open.put("rubric","结合原文知识核对概念与表达，认可不同的正确例子；不推断人格、心理或发音准确度。");lessons.add(lesson);
        }
        for(var item:read("school-units-v2.json",false).path("lessons"))lessons.add(item);
        for(var lesson:lessons) {
            var item=(com.fasterxml.jackson.databind.node.ObjectNode)lesson;
            int year=item.path("minGrade").asInt();
            if(!item.has("unit"))item.put("unit","基础导学");
            if(!item.has("knowledgePoint"))item.put("knowledgePoint",item.path("title").asText());
            if(!item.has("semester"))item.put("semester","全年");
            item.put("schemaVersion",2);
            if(!item.has("level"))item.put("level",year==0?"PRESCHOOL":year<=6?"PRIMARY":year<=9?"JUNIOR":"SENIOR");
        }
    }
    private JsonNode read(String name,boolean compressed) throws IOException {
        try(InputStream raw=new ClassPathResource("education/"+name).getInputStream();
            InputStream input=compressed?new GZIPInputStream(raw):raw) { return json.readTree(input); }
    }
    private synchronized JsonNode shard(String name) {
        if(!shards.containsKey(name)) {
            try { shards.put(name,read(name,true)); }
            catch(IOException e) { throw new RenException("本地词典资源未就绪"); }
            while(shards.size()>4) shards.remove(shards.keySet().iterator().next());
        }
        return shards.get(name);
    }
    public JsonNode lesson(String id) {
        for(JsonNode item:root.path("lessons")) if(item.path("id").asText().equals(id)) return item;
        if(wordLessons!=null&&id.startsWith("word-")){JsonNode item=wordLessons.find(id);if(item!=null)return item;}
        if(courseLibrary!=null&&id.startsWith("course-")){JsonNode item=courseLibrary.find(id);if(item!=null)return item;}
        throw new RenException("课程不存在");
    }
    public static JsonNode contextualStep(JsonNode steps,int index) {
        JsonNode snapshot=steps.get(index).deepCopy();
        if(index<=0||!snapshot.isObject()||!"OPEN".equals(snapshot.path("kind").asText()))return snapshot;
        var context=new LinkedHashSet<String>();int length=0;
        for(int prior=Math.max(0,index-3);prior<index;prior++){
            String text=steps.get(prior).path("text").asText().strip();
            if(!text.isBlank()&&!text.equals(snapshot.path("text").asText())&&!context.contains(text)
                    &&length+text.length()+1<=1000){context.add(text);length+=text.length()+1;}
        }
        if(!context.isEmpty())((com.fasterxml.jackson.databind.node.ObjectNode)snapshot).put("contextText",String.join("\n",context));
        return snapshot;
    }
    public static String learningText(JsonNode step){
        String context=step.path("contextText").asText().strip(),text=step.path("text").asText();
        return context.isBlank()?text:context+"\n"+text;
    }
    public List<Map<String,Object>> lessons(int grade) {
        List<Map<String,Object>> result=new ArrayList<>();
        for(JsonNode item:root.path("lessons")) if(grade>=item.path("minGrade").asInt() && grade<=item.path("maxGrade").asInt()) {
            result.add(summary(item));
        }
        return result;
    }
    static Map<String,Object> summary(JsonNode item) {
        var result=new LinkedHashMap<String,Object>();
        for(String key:List.of("id","title","subject","source","unit","knowledgePoint","semester","level"))result.put(key,item.path(key).asText());
        result.put("minutes",item.path("minutes").asInt());result.put("steps",item.path("steps").size());
        result.put("grade",item.path("minGrade").asInt());result.put("version",EducationLearningFlow.digest(item.toString()));
        return result;
    }
    public void suitable(String id,int grade) {
        JsonNode item=lesson(id);
        if(grade<item.path("minGrade").asInt() || grade>item.path("maxGrade").asInt()) throw new RenException("课程与当前学段不匹配");
    }
    public JsonNode book(String id) {
        for(JsonNode item:root.path("books")) if(item.path("id").asText().equals(id)) return item;
        return null;
    }
    public List<Map<String,Object>> books(int grade,String query) {
        List<Map<String,Object>> result=new ArrayList<>();
        for(JsonNode item:root.path("books")) if(grade>=item.path("minGrade").asInt() && grade<=item.path("maxGrade").asInt()
            && (query.isBlank() || (item.path("title").asText()+item.path("tags")).contains(query))) {
            Map<String,Object> value=json.convertValue(item,Map.class); value.remove("paragraphs");
            value.put("paragraphCount",item.path("paragraphs").size()); value.put("readable",true);
            value.put("reason","适合当前学段，可在设备逐段听读；也可随时停止。"); result.add(value);
        }
        return result;
    }
    public Map<String,Object> dictionary(String query) {
        return dictionary(query,true,0);
    }
    public Map<String,Object> dictionary(String query,int reading){return dictionary(query,true,reading);}
    public Map<String,Object> dictionaryForDevice(String query) {
        // Optional Internet meanings must not block a spoken lookup. Both
        // device and web use the same local pronunciation/audio resources.
        return dictionary(query,false,0);
    }
    public Map<String,Object> dictionaryForDevice(String query,int reading){return dictionary(query,false,reading);}
    private Map<String,Object> dictionary(String query,boolean online,int reading) {
        String q=query==null?"":query.strip();
        if(EducationWords.lookupValid(q))return english(EducationWords.lookupKey(q),online);
        if(q.isEmpty() || q.codePointCount(0,q.length())>16) throw new RenException("请输入最多16个汉字，或不超过32个字母的英文词语");
        Map<String,Object> result=new LinkedHashMap<>(); result.put("query",q);
        if(!q.codePoints().allMatch(c->Character.UnicodeScript.of(c)==Character.UnicodeScript.HAN)) throw new RenException("请选择中文汉字词语，或英文单词");
        result.put("language","zh"); result.put("source","Make Me a Hanzi / CC-CEDICT；教学短释义为本项目示范");
        result.put("meaningZh",root.path("chinese").path(q).asText("暂无经整理的中文短释义，可参考来源释义；教学解释需核对。"));
        JsonNode entries=shard(String.format("words-%02d.json.gz",q.codePointAt(0)%64)).path(q);
        List<Map<String,String>> senses=new ArrayList<>();
        for(JsonNode entry:entries) senses.add(Map.of("pinyin",toneMarks(entry.path("pinyin").asText()),"definitionEn",entry.path("definitionEn").asText()));
        result.put("senses",senses.stream().limit(16).toList());
        List<String> readings=senses.stream().map(s->s.get("pinyin")).distinct().limit(16).toList();
        String preferred=classroomReadings.path(q).asText();
        if(preferred.isBlank()&&dictionaryLibrary!=null)preferred=dictionaryLibrary.supplementReading(q);
        if(!preferred.isBlank()){
            var ordered=new LinkedHashSet<String>();ordered.add(preferred);ordered.addAll(readings);
            readings=ordered.stream().limit(16).toList();
        }
        int selected=readings.isEmpty()?0:Math.max(0,Math.min(reading,readings.size()-1));
        List<String> syllables=readings.isEmpty()?List.of():EducationPinyin.syllables(readings.get(selected));
        if(q.endsWith("儿")&&q.codePointCount(0,q.length())==syllables.size()+1&&!syllables.isEmpty()
            &&syllables.getLast().endsWith("r")&&!syllables.getLast().endsWith("er")){
            var separated=new ArrayList<>(syllables);
            String last=separated.removeLast();separated.add(last.substring(0,last.length()-1));separated.add("r");syllables=separated;
        }
        List<String> pronunciationSyllables=syllables;
        boolean aligned=syllables.size()==q.codePointCount(0,q.length());
        List<Map<String,Object>> glyphs=new ArrayList<>();
        q.codePoints().forEach(code->{
            String ch=new String(Character.toChars(code)); JsonNode info=characters.path(ch);
            JsonNode graphics=shard(String.format("strokes-%02d.json.gz",code%64)).path(ch);
            Map<String,Object> glyph=new LinkedHashMap<>(); glyph.put("character",ch);
            Set<String> allReadings=new LinkedHashSet<>();
            String teachingReading=classroomReadings.path(ch).asText();
            if(!teachingReading.isBlank())allReadings.add(teachingReading);
            for(JsonNode value:info.path("pinyin"))allReadings.add(value.asText());
            for(JsonNode value:shard(String.format("words-%02d.json.gz",code%64)).path(ch)){
                String candidate=toneMarks(value.path("pinyin").asText());
                if(!candidate.isBlank()&&!candidate.contains(" "))allReadings.add(candidate);
            }
            String pronunciation=aligned?pronunciationSyllables.get(glyphs.size()):allReadings.stream().findFirst().orElse("");
            glyph.put("pinyin",pronunciation.isBlank()?List.of():List.of(pronunciation));
            glyph.put("allReadings",List.copyOf(allReadings));glyph.put("contextPinyin",aligned?pronunciation:"");
            glyph.put("pinyinStatus",aligned?"CONTEXT":pronunciation.isBlank()?"UNAVAILABLE":"DEFAULT");
            glyph.put("pinyinDiagram",EducationPinyin.describe(pronunciation));
            var diagram=(Map<?,?>)glyph.get("pinyinDiagram");
            String audioKey=Objects.toString(diagram.get("key"),"");
            glyph.put("pinyinAudioAvailable",EducationPinyinAudio.available(audioKey));
            glyph.put("pinyinAudioExample",EducationPinyinAudio.example(audioKey));
            glyph.put("radical",info.path("radical").asText()); glyph.put("definitionEn",info.path("definition").asText());
            glyph.put("strokes",graphics.path("strokes").isArray()?graphics.path("strokes"):List.of());
            glyph.put("strokeCount",graphics.path("strokes").isArray()?graphics.path("strokes").size():info.path("strokeCount").asInt());
            glyph.put("medians",graphics.path("medians").isArray()?graphics.path("medians"):List.of());
            glyph.put("strokeAvailable",graphics.path("medians").isArray()&&!graphics.path("medians").isEmpty());glyphs.add(glyph);
        });
        result.put("characters",glyphs); result.put("pinyin",!readings.isEmpty()?readings.get(selected):
            String.join(" ",glyphs.stream().map(g->((List<?>)g.get("pinyin")).isEmpty()?"":((List<?>)g.get("pinyin")).getFirst().toString()).toList()));
        if(readings.isEmpty()&&!result.get("pinyin").toString().isBlank())readings=List.of(result.get("pinyin").toString());
        result.put("readings",readings);result.put("selectedReading",selected);
        result.put("multipleReadings",readings.size()>1);
        result.put("containsPolyphonicCharacters",glyphs.stream().anyMatch(g->((List<?>)g.get("allReadings")).size()>1));
        String pictureWord=englishForMeaning(q);
        boolean picture=pictureWord!=null&&new ClassPathResource("education/illustrations/"+pictureWord+".png").exists();
        if(picture){result.put("illustrationKey",pictureWord);result.put("illustrationUrl","/education/illustrations/"+pictureWord+".png");}
        result.put("schemaVersion",2);result.put("capabilities",Map.of("stroke",glyphs.stream().anyMatch(g->Boolean.TRUE.equals(g.get("strokeAvailable"))),
            "pinyinDiagram",glyphs.stream().anyMatch(g->!((Map<?,?>)g.get("pinyinDiagram")).isEmpty()),"meaningIllustration",picture,
            "curatedMeaning",root.path("chinese").has(q),"phoneticScoring",false));
        result.put("illustrationAvailable",picture);
        result.put("notice","字库笔顺按来源显示；不同字形、繁简体须分别核对。多音字请结合词义选择读音。");
        return enrich(result,online);
    }
    public boolean teachingEnglish(String q){return q!=null&&root.path("english").has(q);}
    /** Pronunciation-only checks must not acquire full online dictionary definitions. */
    public List<String> localCharacterPronunciation(String character){
        if(character==null||character.codePointCount(0,character.length())!=1||!character.codePoints().allMatch(c->Character.UnicodeScript.of(c)==Character.UnicodeScript.HAN))return List.of();
        String preferred=classroomReadings.path(character).asText();
        if(!preferred.isBlank())return List.of(preferred);
        JsonNode entries=shard(String.format(Locale.ROOT,"words-%02d.json.gz",character.codePointAt(0)%64)).path(character);
        if(entries.isArray()&&!entries.isEmpty()){
            List<String> syllables=EducationPinyin.syllables(toneMarks(entries.get(0).path("pinyin").asText()));
            if(syllables.size()==1)return List.of(syllables.getFirst());
        }
        JsonNode readings=characters.path(character).path("pinyin");
        return readings.isArray()&&!readings.isEmpty()?List.of(readings.get(0).asText()):List.of();
    }
    public boolean knownEnglishWord(String q){
        if(!EducationWords.lookupValid(q))return false;
        String key=EducationWords.lookupKey(q);
        if(teachingEnglish(key)||!cmu(key).isEmpty()||(dictionaryLibrary!=null&&dictionaryLibrary.knownEnglish(key)))return true;
        return key.matches(".*[ '-].*")&&Arrays.stream(key.split("[ '-]+")).allMatch(part->!cmu(part).isEmpty());
    }
    public String englishForMeaning(String meaning){
        String found=null;var fields=root.path("english").fields();
        while(fields.hasNext()){
            var entry=fields.next();boolean same=Arrays.asList(entry.getValue().path("meaningZh").asText().split("[；;、，,]")).contains(meaning);
            if(same){if(found!=null)return null;found=entry.getKey();}
        }return found;
    }
    private Map<String,Object> english(String q,boolean online) {
        Map<String,Object> result=new LinkedHashMap<>(); result.put("query",q); result.put("language","en");
        result.put("letters",EducationWords.spelling(q));
        JsonNode own=root.path("english").path(q);
        boolean illustrated=teachingEnglish(q)&&new ClassPathResource("education/illustrations/"+q+".png").exists();
        if(illustrated)result.put("illustrationUrl","/education/illustrations/"+q+".png");
        result.put("meaningZh",own.path("meaningZh").asText(q.length()==1?"英文字母 "+q.toUpperCase(Locale.ROOT):"暂无经整理的中文释义"));
        result.put("graphemes",own.path("graphemes").isArray()?own.path("graphemes"):List.of());
        result.put("phonemes",own.path("phonemes").isArray()?own.path("phonemes"):List.of());
        result.put("graphemePositions",EducationGraphemes.positions(q,own.path("graphemes").isArray()?json.convertValue(own.path("graphemes"),List.class):List.of()));
        result.put("teachingType",own.path("teachingType").asText("unavailable"));
        result.put("teachingNote",own.path("teachingNote").asText("该词尚无人工编排的分组，不自动猜测字母与音素对应。"));
        result.put("reviewStatus",own.path("reviewStatus").asText("UNAVAILABLE"));
        result.put("source",own.path("source").asText("CMUdict / Free Dictionary API"));
        result.put("audioUrl",""); result.put("phonetic",""); result.put("definitions",List.of());
        if(own.path("phonemes").isArray()&&!own.path("phonemes").isEmpty())result.put("phonetic","/"+String.join("",json.convertValue(own.path("phonemes"),List.class))+"/");
        // Prepared teaching words stay fully offline; an optional community lookup must not delay a lesson.
        JsonNode remote=dictionaryLibrary==null&&online&&own.isMissingNode()&&q.length()>1?onlineEnglish(q):null;
        if(remote!=null && remote.isArray() && !remote.isEmpty()) {
            JsonNode entry=remote.get(0); result.put("phonetic",entry.path("phonetic").asText());
            result.put("definitions",entry.path("meanings")); result.put("entryLicense",entry.path("license"));
            for(JsonNode phonetic:entry.path("phonetics")) {
                String url=phonetic.path("audio").asText();
                if(url.startsWith("//")) url="https:"+url;
                if(allowedAudio(url)) { result.put("audioUrl",url); result.put("audioLicense",phonetic.path("license")); break; }
            }
        }
        var recording=audio==null?null:audio.recording(q);
        boolean wordAudio=recording!=null||EducationWords.timeAbbreviation(q)||new ClassPathResource("education/audio/word-"+q+".wav").exists()||(q.length()==1&&new ClassPathResource("education/audio/letter-"+q+".wav").exists())||(audio!=null&&audio.dynamicAvailable()&&knownEnglishWord(q));
        boolean phonics=own.path("graphemes").size()>0;
        boolean phonicsAudio=phonics&&new ClassPathResource("education/audio/phonics-"+q+".wav").exists();
        result.put("wordAudioAvailable",wordAudio);result.put("spellAudioAvailable",EducationWords.valid(q));
        if(recording!=null)result.put("wordRecording",recording);
        if(online&&recording==null&&commonsAudio!=null&&commonsAudio.supports(q)&&knownEnglishWord(q))
            result.put("lookupWordRecording",true);
        result.put("wordAudioLabel",recording!=null?recording.label():wordAudio?"英式合成示范":"暂无整词示范音");
        List<Map<String,String>> variants=new ArrayList<>();
        for(JsonNode variant:englishVariants.path(q))variants.add(Map.of(
            "id",variant.path("id").asText(),"label",variant.path("label").asText(),
            "phonetic",variant.path("phonetic").asText(),"example",variant.path("example").asText()));
        if(!variants.isEmpty())result.put("wordPronunciations",variants);
        result.put("arpabet",cmu(q)); result.put("phonicsAvailable",phonics&&phonicsAudio);
        result.put("schemaVersion",2);result.put("capabilities",Map.of("wordAudio",wordAudio,"spelling",EducationWords.valid(q),
            "phonics",phonics&&phonicsAudio,"phonicsDiagram",phonics,"meaningIllustration",illustrated,
            "curatedMeaning",own.has("meaningZh"),"phoneticScoring",false));
        result.put("notice",own.path("graphemes").size()>0?"字母拼写与组合拼读分别展示；当前拼读为经编排的英式示范。":"暂无已编排的字母组合拼读，不自动猜分；可练习字母拼写并查看词典发音。");
        return enrich(result,online);
    }
    boolean hasEnglishVariant(String word,String id){
        for(JsonNode variant:englishVariants.path(EducationWords.lookupKey(word)))if(variant.path("id").asText().equals(id))return true;
        return false;
    }
    private Map<String,Object> enrich(Map<String,Object> result,boolean web) {
        if(dictionaryLibrary==null)return result;
        String query=result.get("query").toString(),language=result.get("language").toString();
        var found=dictionaryLibrary.lookup(query,language,web?10000:3200);JsonNode data=found.data();
        List<Map<String,Object>> definitions=new ArrayList<>();
        if(data!=null&&data.path("definitions").isArray())definitions.addAll(json.convertValue(data.path("definitions"),List.class));
        String localMeaning=Objects.toString(result.get("meaningZh"),"");
        if(definitions.stream().noneMatch(d->"zh".equals(d.get("language")))&&!localMeaning.isBlank()&&!localMeaning.startsWith("暂无"))
            definitions.addFirst(Map.of("text",localMeaning,"language","zh","partOfSpeech","","reading","","examples",List.of(),"teaching",true));
        if(language.equals("zh")&&definitions.isEmpty()){
            for(Object raw:(List<?>)result.getOrDefault("senses",List.of())){var sense=(Map<?,?>)raw;String english=Objects.toString(sense.get("definitionEn"),"");if(!english.isBlank())definitions.add(Map.of("text",english,"language","en","reading",Objects.toString(sense.get("pinyin"),""),"examples",List.of(),"source","CC-CEDICT 原始英文释义"));}
            if(definitions.isEmpty()&&query.codePointCount(0,query.length())==1)
                for(Object raw:(List<?>)result.getOrDefault("characters",List.of())){var glyph=(Map<?,?>)raw;String english=Objects.toString(glyph.get("definitionEn"),"");if(!english.isBlank())definitions.add(Map.of("text",english,"language","en","examples",List.of(),"source","Make Me a Hanzi 原始英文释义"));}
        }
        result.put("dictionaryDefinitions",definitions);result.put("dictionarySources",data==null?List.of():data.path("sources"));
        result.put("inflections",data==null?List.of():data.path("inflections"));
        result.put("sourceHeadword",data==null?query:data.path("sourceHeadword").asText(query));
        if(language.equals("en")&&data!=null&&audio!=null&&audio.dynamicAvailable()&&dictionaryLibrary.knownEnglish(query)){
            result.put("wordAudioAvailable",true);if(!result.containsKey("wordRecording"))result.put("wordAudioLabel","英式合成示范");var capabilities=new LinkedHashMap<String,Object>((Map<String,Object>)result.get("capabilities"));capabilities.put("wordAudio",true);result.put("capabilities",capabilities);
        }
        if(data!=null&&!data.path("phonetic").asText().isBlank())result.put("phonetic",data.path("phonetic").asText());
        // Teaching cards and speech use the reviewed short meaning. A general
        // dictionary may include rare, derogatory or age-inappropriate senses.
        // Keep those source entries available for reference, without replacing
        // a curated teaching definition such as cat -> 猫.
        boolean curated = result.get("capabilities") instanceof Map<?,?> caps
            && Boolean.TRUE.equals(caps.get("curatedMeaning"));
        if(!curated)definitions.stream().filter(d->"zh".equals(d.get("language"))).findFirst()
            .ifPresent(d->result.put("meaningZh",DictionaryLibrary.clip(Objects.toString(d.get("text"),""),180)));
        boolean local="en".equals(language)?knownEnglishWord(query):((List<Map<String,Object>>)result.get("characters")).stream().anyMatch(c->!((List<?>)c.get("pinyin")).isEmpty());
        String status=!definitions.isEmpty()?"FOUND":local||found.status().equals("FOUND")?"PARTIAL":found.status();
        result.put("dictionaryStatus",status);result.put("dictionaryStale",found.stale());
        result.put("dictionaryNotice",status.equals("PARTIAL")&&language.equals("zh")&&query.codePointCount(0,query.length())>1
            ?"暂未找到整词释义。已提供的逐字读音与字形可在学习演示中查看。":found.stale()?"当前显示已缓存的来源内容；在线更新暂未完成。":
            data!=null&&data.path("incomplete").asBoolean()?data.path("localDefinition").asBoolean()?"当前展示来源释义节选，完整资料请查看词条来源。":"部分来源字形的释义暂未取得，当前显示已取得的义项；完整内容可查看词条来源。":
            found.status().equals("UNAVAILABLE")?!definitions.isEmpty()?"当前展示本地已有的来源释义；在线补充暂未取得。":"当前来源没有可核实释义，以下先展示已确认的基础资料。":
            status.equals("NOT_FOUND")?"当前来源尚未收录这个词条，可核对拼写或查询其他字词。":
            status.equals("PARTIAL")?"当前仅有部分读音或字形资料，来源尚无完整释义。":"");
        return result;
    }
    public Map<String,Object> dictionaryInfo(){return dictionaryLibrary==null?Map.of("englishEntries",0,"onlineEnabled",false):dictionaryLibrary.info();}
    public Map<String,Object> dictionarySearch(String query,String language,int page) {
        String q=query==null?"":query.strip();int number=Math.max(1,Math.min(page,50000));
        if(!Set.of("zh","en").contains(language))throw new RenException("请选择中文或英文词典");
        if("en".equals(language)){
            var words=dictionaryLibrary==null?List.<String>of():dictionaryLibrary.suggestions(q,number);
            return Map.of("items",words.stream().limit(20).map(w->Map.of("word",w,"pinyin","")).toList(),"page",number,"hasMore",words.size()>20);
        }
        if(!q.matches("[\\p{IsLatin}:1-5]{1,20}")&&!q.matches("部首[:：][\\p{IsHan}⺀-⻿]"))throw new RenException("请输入拼音，例如 ming，或部首:氵");
        boolean toneSpecified=q.matches(".*[1-5]$")||Normalizer.normalize(q,Normalizer.Form.NFD).matches(".*[\\u0300\\u0301\\u0304\\u030c].*");
        String key=pinyinSearchKey(q,toneSpecified);boolean radical=q.startsWith("部首");
        String radicalKey=radical?q.substring(q.indexOf(':')>=0?q.indexOf(':')+1:q.indexOf('：')+1):"";
        List<Map<String,Object>> choices=new ArrayList<>();var fields=characters.fields();
        while(fields.hasNext()){
            var field=fields.next();boolean match=radical&&radicalKey.equals(field.getValue().path("radical").asText());
            if(!radical)for(JsonNode pinyin:field.getValue().path("pinyin"))if(pinyinSearchKey(pinyin.asText(),toneSpecified).equals(key)){match=true;break;}
            if(match)choices.add(Map.of("word",field.getKey(),"pinyin",field.getValue().path("pinyin")));
        }
        return Map.of("items",choices.stream().skip((number-1)*20L).limit(20).toList(),"page",number,"hasMore",choices.size()>number*20);
    }
    private static String pinyinSearchKey(String value,boolean tones){
        String text=toneMarks(value.toLowerCase(Locale.ROOT).replace("v","ü"));
        text=Normalizer.normalize(text,Normalizer.Form.NFD).replace("u\u0308","v");
        return tones?text:text.replaceAll("\\p{M}","");
    }
    JsonNode onlineEnglish(String q) {
        synchronized(onlineCache){if(onlineCache.containsKey(q)) return onlineCache.get(q);}
        synchronized(onlineMisses){if(onlineMisses.getOrDefault(q,0L)>System.nanoTime())return null;onlineMisses.remove(q);}
        try {
            var request=HttpRequest.newBuilder(URI.create("https://api.dictionaryapi.dev/api/v2/entries/en/"+java.net.URLEncoder.encode(q,java.nio.charset.StandardCharsets.UTF_8).replace("+","%20"))).timeout(Duration.ofSeconds(3)).GET().build();
            var response=http.send(request,HttpResponse.BodyHandlers.ofInputStream());
            try(var input=response.body()) {
                byte[] bytes=input.readNBytes(65537);
                if(response.statusCode()==200 && bytes.length<=65536) {
                    JsonNode value=json.readTree(bytes);
                    synchronized(onlineCache){onlineCache.put(q,value);while(onlineCache.size()>100) onlineCache.remove(onlineCache.keySet().iterator().next());}
                    return value;
                }
            }
        } catch(Exception ignored) { /* Offline resources remain usable. Never log response or credentials. */ }
        synchronized(onlineMisses){onlineMisses.put(q,System.nanoTime()+Duration.ofMinutes(10).toNanos());while(onlineMisses.size()>100)onlineMisses.remove(onlineMisses.keySet().iterator().next());}
        return null;
    }
    public static boolean allowedAudio(String value) {
        try { URI uri=URI.create(value); String host=uri.getHost();
            return "https".equals(uri.getScheme()) && uri.getUserInfo()==null && (uri.getPort()==-1 || uri.getPort()==443)
                && host!=null && (host.equals("api.dictionaryapi.dev") || host.endsWith(".wikimedia.org") || host.endsWith(".gstatic.com"));
        } catch(Exception e) { return false; }
    }
    private List<String> cmu(String q) {
        // One lazy, immutable index rather than decompressing 135k lines on
        // every recognition candidate, confirmation and final word card.
        var index=pronunciationIndex;
        if(index==null)synchronized(this){
            index=pronunciationIndex;
            if(index==null){
                Map<String,List<String>> loaded=new HashMap<>();
                try(var raw=new ClassPathResource("education/cmudict.txt.gz").getInputStream();var gzip=new GZIPInputStream(raw);
                    var lines=new BufferedReader(new InputStreamReader(gzip,StandardCharsets.UTF_8))){
                    String line;
                    while((line=lines.readLine())!=null){
                        int space=line.indexOf(' ');if(space<1)continue;
                        String key=line.substring(0,space).replaceFirst("\\(\\d+\\)$","");
                        if(!EducationWords.valid(key))continue;
                        var phones=loaded.computeIfAbsent(key,k->new ArrayList<>());
                        if(phones.size()<4)phones.add(line.substring(space+1).strip());
                    }
                }catch(IOException e){throw new RenException("本地英文发音词典未就绪");}
                loaded.replaceAll((key,phones)->List.copyOf(phones));
                pronunciationIndex=index=Map.copyOf(loaded);
            }
        }
        return index.getOrDefault(q,List.of());
    }
    public static String toneMarks(String value) {
        var matcher=java.util.regex.Pattern.compile("([A-Za-züÜ:]+)([1-5])").matcher(value);
        StringBuilder out=new StringBuilder();
        while(matcher.find()) {
            String word=matcher.group(1).replace("u:","ü").toLowerCase(Locale.ROOT); int tone=Integer.parseInt(matcher.group(2));
            int at=word.indexOf('a'); if(at<0) at=word.indexOf('e'); if(at<0 && word.contains("ou")) at=word.indexOf('o');
            if(at<0) for(int i=word.length()-1;i>=0;i--) if("aeiouü".indexOf(word.charAt(i))>=0) {at=i;break;}
            if(tone<5 && at>=0) {
                String vowels="aeiouü"; String[] marks={"āáǎà","ēéěè","īíǐì","ōóǒò","ūúǔù","ǖǘǚǜ"};
                word=word.substring(0,at)+marks[vowels.indexOf(word.charAt(at))].charAt(tone-1)+word.substring(at+1);
            }
            matcher.appendReplacement(out,java.util.regex.Matcher.quoteReplacement(word));
        }
        matcher.appendTail(out); return out.toString();
    }
    public static String asciiPinyin(String value) {
        return Normalizer.normalize(value.replace("ü","v"),Normalizer.Form.NFD).replaceAll("\\p{M}","");
    }
}
