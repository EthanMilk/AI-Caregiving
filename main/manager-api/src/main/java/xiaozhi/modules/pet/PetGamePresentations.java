package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.math.BigDecimal;
import java.math.MathContext;
import java.security.MessageDigest;
import java.util.*;
import org.springframework.core.io.ClassPathResource;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.education.EducationCatalog;
import xiaozhi.modules.education.EducationService;

/** Reviewed premises and immutable presentation/assessment bindings. */
final class PetGamePresentations {
    static final String RESOURCE="education/pet-game-prompts-v1.json";
    private final ObjectMapper json;
    private final Map<String,JsonNode> reviewed;
    private final String resourceHash;
    PetGamePresentations(ObjectMapper json){
        this.json=json;
        try(var input=new ClassPathResource(RESOURCE).getInputStream()){
            byte[] bytes=input.readAllBytes();resourceHash=hash(bytes);
            var data=json.readTree(bytes);
            if(data.path("schemaVersion").asInt()!=1||!data.path("entries").isArray())throw new IllegalStateException();
            var entries=new LinkedHashMap<String,JsonNode>();
            for(var entry:data.path("entries")){
                String lesson=entry.path("lessonId").asText(),q=entry.path("sourceQuestionSha256").asText(),t=entry.path("sourceTextSha256").asText();
                if(!lesson.matches("[a-zA-Z0-9_-]{1,100}")||!q.matches("[0-9a-f]{64}")||!t.matches("[0-9a-f]{64}")
                    ||!entry.path("courseSemanticSha256").asText().matches("[0-9a-f]{64}")
                    ||!entry.path("eligible").isBoolean()||!entry.path("stepIndex").isInt()||entry.path("stepIndex").asInt()<0
                    ||!entry.path("question").isTextual()||entry.path("question").asText().getBytes(StandardCharsets.UTF_8).length>400)
                    throw new IllegalStateException();
                if(entry.path("eligible").asBoolean()&&entry.path("question").asText().isBlank())throw new IllegalStateException();
                if(entries.put(lesson+"|"+q+"|"+t,entry.deepCopy())!=null)throw new IllegalStateException();
            }
            if(entries.size()!=data.path("stepCount").asInt())throw new IllegalStateException();
            reviewed=Collections.unmodifiableMap(entries);
        }catch(Exception error){throw unavailable();}
    }
    static final class Unavailable extends RenException {
        Unavailable(){super("这次题目暂时无法确定完整条件，可以选择其他知识点或直接学习。");}
    }
    private static Unavailable unavailable(){return new Unavailable();}
    static String hash(String value){return hash(value.getBytes(StandardCharsets.UTF_8));}
    private static String hash(byte[] bytes){
        try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));}
        catch(Exception error){throw new IllegalStateException("SHA-256 unavailable");}
    }
    private static String key(String lesson,JsonNode step){
        return lesson+"|"+hash(step.path("question").asText())+"|"+hash(step.path("text").asText());
    }
    private JsonNode definition(String lesson,JsonNode step){return reviewed.get(key(lesson,step));}
    static String courseHash(String lesson,JsonNode course){
        var parts=new ArrayList<String>();
        for(var step:course.path("steps"))parts.add(hash(step.path("question").asText())+":"+hash(step.path("text").asText()));
        return hash(lesson+"|"+hash(course.path("title").asText())+"|"+String.join("|",parts));
    }
    ObjectNode selectStatic(String lesson,JsonNode course,int start){
        var steps=course.path("steps");
        if(!steps.isArray()||steps.isEmpty()||start<0||start>=steps.size())throw unavailable();
        for(int offset=0;offset<steps.size();offset++){
            int index=(start+offset)%steps.size();var raw=EducationCatalog.contextualStep(steps,index);
            var entry=definition(lesson,raw);
            boolean exact=entry!=null&&entry.path("eligible").asBoolean()&&entry.path("stepIndex").asInt()==index
                &&courseHash(lesson,course).equals(entry.path("courseSemanticSha256").asText());
            String geometry=geometryQuestion(raw);
            if(!exact){
                boolean contract=geometry!=null&&reviewed.values().stream().anyMatch(e->e.path("eligible").asBoolean()
                    &&lesson.equals(e.path("lessonId").asText())&&index==e.path("stepIndex").asInt()
                    &&hash(raw.path("question").asText()).equals(e.path("sourceQuestionSha256").asText()));
                if(!contract)continue;
                requireGeometryAnswer(raw);
                var source=(ObjectNode)raw;source.put("knowledgeId",lesson+":"+index);source.put("source",course.path("source").asText("适龄课程"));
                return freeze(lesson,source,geometry,"STRUCTURED_GEOMETRY",resourceHash,index,courseHash(lesson,course));
            }
            var source=(ObjectNode)raw;source.put("knowledgeId",lesson+":"+index);
            source.put("source",course.path("source").asText("适龄课程"));
            String prompt=entry.path("question").asText();
            if(geometry!=null){requireGeometryAnswer(source);if(!geometry.equals(prompt))throw unavailable();}
            return freeze(lesson,source,prompt,"STATIC_REVIEWED",resourceHash,index,entry.path("courseSemanticSha256").asText());
        }
        throw unavailable();
    }
    ObjectNode conversation(JsonNode raw){
        if(!raw.isObject()||!raw.path("question").isTextual()||raw.path("question").asText().isBlank()
            ||raw.path("question").asText().length()>120)throw unavailable();
        return freeze("conversation",(ObjectNode)raw,raw.path("question").asText(),"MODEL_GROUNDED","",-1,"");
    }
    private ObjectNode freeze(String lesson,ObjectNode raw,String prompt,String mode,String metadata,int index,String courseHash){
        ObjectNode step=raw.deepCopy();String original=step.path("question").asText();
        step.put("sourceQuestion",original);step.put("question",prompt);
        var frame=json.createObjectNode();frame.put("formatVersion",1);frame.put("lessonId",lesson);
        frame.put("mode",mode);frame.put("sourceQuestionSha256",hash(original));frame.put("sourceTextSha256",hash(step.path("text").asText()));
        frame.put("questionSha256",hash(prompt));frame.put("titleSha256",hash(step.path("title").asText()));
        frame.put("scoringSha256",scoringHash(step));frame.put("metadataSha256",metadata);frame.put("stepIndex",index);
        frame.put("courseSemanticSha256",courseHash);frame.put("snapshotSha256",frameDigest(frame));
        step.set("gamePresentation",frame);return step;
    }
    private static String frameDigest(JsonNode frame){
        var parts=new ArrayList<String>();
        for(String name:List.of("formatVersion","lessonId","mode","sourceQuestionSha256","sourceTextSha256","questionSha256",
            "titleSha256","scoringSha256","metadataSha256","stepIndex","courseSemanticSha256"))parts.add(frame.path(name).asText());
        return hash(String.join("|",parts));
    }
    private String scoringHash(JsonNode step){
        var fields=json.createObjectNode();
        for(String name:List.of("question","kind","requiredText","rubric","wordGoal"))fields.put(name,step.path(name).asText());
        fields.put("learningText",EducationCatalog.learningText(step));
        fields.set("accepted",step.path("accepted").isArray()?step.path("accepted"):json.createArrayNode());
        return hash(fields.toString());
    }
    String question(String lesson,JsonNode step){
        if(step.has("gamePresentation")){
            var frame=step.path("gamePresentation");
            if(!frame.isObject()||frame.path("formatVersion").asInt()!=1||!lesson.equals(frame.path("lessonId").asText())
                ||!step.path("sourceQuestion").isTextual()||!hash(step.path("sourceQuestion").asText()).equals(frame.path("sourceQuestionSha256").asText())
                ||!hash(step.path("text").asText()).equals(frame.path("sourceTextSha256").asText())
                ||!hash(step.path("question").asText()).equals(frame.path("questionSha256").asText())
                ||!hash(step.path("title").asText()).equals(frame.path("titleSha256").asText())
                ||!scoringHash(step).equals(frame.path("scoringSha256").asText()))throw unavailable();
            String expected=frameDigest(frame);
            if(!expected.equals(frame.path("snapshotSha256").asText())||step.path("question").asText().isBlank())throw unavailable();
            return step.path("question").asText();
        }
        // A legacy source question is itself the old presentation snapshot.
        // Replay only when the reviewed complete question is exactly unchanged.
        var entry=definition(lesson,step);
        if(entry!=null&&entry.path("eligible").asBoolean()&&entry.path("question").asText().equals(step.path("question").asText()))
            return step.path("question").asText();
        throw unavailable();
    }
    boolean replayable(String lesson,JsonNode step){try{question(lesson,step);return true;}catch(RenException error){return false;}}
    static String geometryQuestion(JsonNode step){
        String question=step.path("question").asText(),material=step.path("text").asText();
        if(question.matches("这个长方形(?:的)?(?:周长|面积).*[？?]")){
            var found=java.util.regex.Pattern.compile("长([0-9]+(?:\\.[0-9]+)?)厘米[、，,\\s]*宽([0-9]+(?:\\.[0-9]+)?)厘米").matcher(material);
            if(!found.find())throw unavailable();
            String a=found.group(1),b=found.group(2);if(found.find())throw unavailable();positive(a);positive(b);
            return "一个长方形长"+a+"厘米、宽"+b+"厘米。\n"+question;
        }
        if(question.equals("这个直角三角形斜边长是多少？")){
            var found=java.util.regex.Pattern.compile("两条直角边长为([0-9]+(?:\\.[0-9]+)?)和([0-9]+(?:\\.[0-9]+)?)").matcher(material);
            if(!found.find())throw unavailable();
            String a=found.group(1),b=found.group(2);if(found.find())throw unavailable();positive(a);positive(b);
            return "一个直角三角形的两条直角边长分别为"+a+"和"+b+"。\n"+question;
        }
        return null;
    }
    private static BigDecimal positive(String value){
        if(value.length()>16)throw unavailable();var number=new BigDecimal(value);
        if(number.signum()<=0||number.compareTo(new BigDecimal("1000000"))>0)throw unavailable();return number;
    }
    private static void requireGeometryAnswer(JsonNode step){
        String question=step.path("question").asText(),material=step.path("text").asText();BigDecimal expected;
        if(question.matches("这个长方形(?:的)?(?:周长|面积).*[？?]")){
            var values=java.util.regex.Pattern.compile("长([0-9]+(?:\\.[0-9]+)?)厘米[、，,\\s]*宽([0-9]+(?:\\.[0-9]+)?)厘米").matcher(material);
            if(!values.find())throw unavailable();var a=positive(values.group(1));var b=positive(values.group(2));
            expected=question.contains("周长")?a.add(b).multiply(BigDecimal.valueOf(2)):a.multiply(b);
        }else{
            var values=java.util.regex.Pattern.compile("两条直角边长为([0-9]+(?:\\.[0-9]+)?)和([0-9]+(?:\\.[0-9]+)?)").matcher(material);
            if(!values.find())throw unavailable();var a=positive(values.group(1));var b=positive(values.group(2));
            var square=a.multiply(a).add(b.multiply(b));expected=square.sqrt(MathContext.DECIMAL128);
            if(expected.multiply(expected).compareTo(square)!=0)throw unavailable();
        }
        if(!Integer.valueOf(100).equals(EducationService.ruleScore(step,expected.stripTrailingZeros().toPlainString())))throw unavailable();
    }
}
