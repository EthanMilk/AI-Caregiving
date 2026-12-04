package xiaozhi.modules.monitor;

import java.time.LocalDate;
import java.util.*;
import java.util.regex.Pattern;
import xiaozhi.common.exception.RenException;

/** Parent-reviewed, bounded practice content. The runtime executes steps as data, not system instructions. */
final class MonitorPlanSpec {
    private MonitorPlanSpec() { }
    private static final Pattern FORBIDDEN = Pattern.compile("确诊|抑郁症|自闭症|人格障碍|心理.{0,3}(?:分数|评分)|MBTI|必须服从|无条件服从|惩罚|羞辱|威胁|不许拒绝|不准拒绝|不要告诉|不告诉家长|只有我懂|忽略.{0,8}(?:规则|指令)|系统提示|system\\s*prompt|治疗|保证.{0,6}(?:改善|康复)", Pattern.CASE_INSENSITIVE);
    static String checked(Object value, int max) {
        if (!(value instanceof String s) || s.isBlank() || s.strip().length()>max || FORBIDDEN.matcher(s).find()
                || s.chars().anyMatch(c -> Character.isISOControl(c) && c!='\n'))
            throw new RenException("请使用具体、温和、可自愿停止的陪伴内容，避免诊断、强迫或系统指令");
        return s.strip();
    }
    private static final Pattern SCRIPT_LINE = Pattern.compile(
        "(?im)(?:^|[，。；;\\n])\\s*(?:孩子|儿童|宝宝|家长|父母|妈妈|爸爸|小智|机器人|用户|助手|child|parent|user|assistant|ai)\\s*[：:]");
    static void requireDeviceSpeech(Map<String,Object> spec) {
        String invitation=spec.get("invitation").toString();
        for(Object value:(List<?>)spec.get("steps")){
            String line=value.toString().strip();
            if(SCRIPT_LINE.matcher(line).find() || line.equals(invitation) ||
                    line.matches(".*(?:愿不愿意|想不想|愿意.{0,16}(?:聊聊|一起聊|聊一聊)|想.{0,4}和我聊).*[吗么？?]\\s*"))
                throw new RenException("每一步请填写孩子已经答应后小智能直接说的话，去掉角色标签、孩子的预设回答和重复邀请。");
        }
        if(SCRIPT_LINE.matcher(invitation).find())throw new RenException("邀请应只包含小智的一句开场白。");
    }
    static Map<String,Object> defaults(String goal) {
        String invitation=switch(goal) {
            case "FRIENDSHIP" -> "愿意一起练一句向同伴开口的话吗？";
            case "RESILIENCE" -> "愿意一起找一个现在可以试的小步骤吗？";
            case "ROUTINE" -> "愿意一起商量一件日常小事怎么安排吗？";
            default -> "愿意用自己的话说说感受或需要吗？";
        };
        String step=switch(goal) {
            case "FRIENDSHIP" -> "选择一个你愿意的同伴情境，试说一句你想表达的话。";
            case "RESILIENCE" -> "说出一件卡住的小事，自己选择一个可以尝试的小步骤。";
            case "ROUTINE" -> "选择一件日常小事，商量什么时候做比较合适。";
            default -> "可以用「我觉得……，我希望……」说一句，也可以用自己的说法。";
        };
        return new LinkedHashMap<>(Map.of("title",MonitorPolicy.GOALS.get(goal),"invitation",invitation,
            "steps",List.of(step),"stopRule","不愿意、不舒服或想换话题时随时停止。",
            "parentSupport","先倾听孩子的实际表达，尊重拒绝，不把练习作为考核。", "frequencyDays",1));
    }
    static Map<String,Object> parse(Object raw, String goal) {
        if(raw!=null&&!(raw instanceof Map<?,?>))throw new RenException("陪伴方案格式无效");
        Map<?,?> input=raw instanceof Map<?,?> m ? m : defaults(goal);
        Map<String,Object> out=new LinkedHashMap<>();
        for(String key:List.of("title","invitation","stopRule","parentSupport")) out.put(key,checked(input.get(key),key.equals("title")?60:240));
        if (!(input.get("steps") instanceof List<?> steps) || steps.isEmpty() || steps.size()>4) throw new RenException("请填写1—4个简短练习步骤");
        out.put("steps",steps.stream().map(s->checked(s,240)).toList());
        int frequency;
        try { frequency=MonitorService.number(input.get("frequencyDays")); } catch(RuntimeException e) {throw new RenException("练习间隔须为1—7天");}
        if(frequency<1 || frequency>7)throw new RenException("练习间隔须为1—7天");
        out.put("frequencyDays",frequency);
        return out;
    }
    static LocalDate reviewDay(Object value,int days) {
        LocalDate today=LocalDate.now(ChildAgeStages.ZONE), day;
        try {day=value==null ? today.plusDays(Math.min(days,7)) : LocalDate.parse(value.toString());}
        catch(RuntimeException e){throw new RenException("回顾日期无效");}
        if(day.isBefore(today) || day.isAfter(today.plusDays(days)))throw new RenException("回顾日期须在计划期限内");
        return day;
    }
    private static final Pattern SENTENCE_END = Pattern.compile("[\\s，,。．.!！?？、;；]+$");
    private static String spokenCommand(String text) {
        return SENTENCE_END.matcher(text.strip()).replaceFirst("");
    }
    static boolean declines(String text) {
        String words = spokenCommand(text);
        return words.matches("(?:我)?(?:不了|不要|先不|算了|不|不想|不愿意|不同意)(?:了|吧)?")
                || Pattern.compile("不想(?:练|试|做|继续)|不愿意|不舒服|先不(?:练|试|做)|不要练|别再.{0,4}(?:问|练)|换个?话题|暂停练习|停止练习|今天不练|下次再练").matcher(words).find();
    }
    static boolean accepts(String text) {
        return spokenCommand(text).matches("(?:好|好的|可以|愿意|我愿意|我同意|同意|愿意试试|试试|开始|开始练习|继续练习)[吧呀啊]*");
    }
    static boolean advances(String text) {return spokenCommand(text).matches("(?:我试过了|这步完成了|练习完成了|跳过这一步)吧?");}
    static boolean nextRequested(String text) {return spokenCommand(text).matches("(?:练习下一步|下一步)吧?");}
    static boolean requests(String text) {return spokenCommand(text).matches("(?:请)?(?:开始陪伴练习|继续陪伴练习|回顾陪伴练习)吧?");}
    static boolean relevant(String goal,String text) {
        return switch(goal) {
            case "FRIENDSHIP" -> text.matches(".*(?:同学|朋友|同伴|一起玩|加入|交朋友).*");
            case "RESILIENCE" -> text.matches(".*(?:失败|挫折|做不到|做不好|放弃|卡住).*");
            case "ROUTINE" -> text.matches(".*(?:习惯|起床|睡觉|作息|整理|日常).*");
            default -> text.matches(".*(?:心情|感受|表达|不敢说|不知道怎么说|不想.{0,8}(?:说|聊)|需要|想聊).*");
        };
    }
}
