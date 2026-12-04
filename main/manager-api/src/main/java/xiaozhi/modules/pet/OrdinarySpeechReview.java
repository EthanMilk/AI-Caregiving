package xiaozhi.modules.pet;

import java.text.Normalizer;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;
import xiaozhi.modules.monitor.MonitorPolicy;

/** Complete, self-contained primary-school questions and dimensional statements. */
final class OrdinarySpeechReview {
    private OrdinarySpeechReview() {}

    private static final String SUBJECT =
        "(?:太阳|月亮|月球|地球|星星|恒星|行星|银河系|四季|春天|夏天|秋天|冬天|昼夜|白天|黑夜|"
        + "彩虹|天空|云朵|云|雨滴|雨水|雨|雪花|雪|露水|雾|冰|水|河流|海洋|潮汐|风|光|阳光|影子|声音|"
        + "植物|树木|树叶|种子|花朵|向日葵|仙人掌|荷花|竹子|动物|蝴蝶|蜜蜂|蚂蚁|大雁|企鹅|鲸鱼|"
        + "燕子|啄木鸟|斑马|长颈鹿|熊猫|青蛙|蝌蚪|三角形|正方形|长方形|圆形|立方体)";
    private static final String UNIT =
        "(?:年|个月|月|星期|周|天|日|小时|分钟|秒钟|秒|千米|公里|米|分米|厘米|毫米|千克|公斤|克|升|毫升)";
    private static final String COUNT = "(?:[0-9]{1,4}|[零〇一二两三四五六七八九十百千]{1,7})";
    private static final String AMOUNT = COUNT + UNIT;
    private static final String OPERAND = "(?:[0-9]{1,4}|[零一二三四五六七八九两]|[一二三四五六七八九]?十[一二三四五六七八九]?)";
    static final Pattern ARITHMETIC = Pattern.compile("(?:请问\\s*)?("+OPERAND+")\\s*"
        +"(加|减|乘以|乘|除以|\\+|-|×|÷)\\s*("+OPERAND+")\\s*(?:等于|得|是)\\s*(?:几|多少)[。!?]*");
    private static final Pattern QUESTION = Pattern.compile("(?:请问|我想知道|请告诉我)?(?:"
        + "(?:什么是|为什么会有|为什么有)" + SUBJECT
        + "|为什么" + SUBJECT + "(?:会发光|会结冰|会融化|会发芽|会变色|是蓝色的|能传播)"
        + "|" + SUBJECT + "(?:是什么|是什么颜色的?|是怎么形成的|是怎样形成的|有哪些特点|生活在哪里|"
        + "为什么(?:会)?(?:发光|发亮|下落|流动|变色|融化|结冰|开花|发芽|迁徙|冬眠|有圆缺|是蓝色的))"
        + "|(?:请)?(?:介绍|讲讲)(?:一下)?" + SUBJECT
        + "|" + AMOUNT + "(?:里|里面)?(?:一共|总共)?(?:有|等于|是)(?:多少|几)" + UNIT
        + ")(?:呢|呀|啊)?[。!?]?");
    private static final Pattern QUANTITY_SENTENCE = Pattern.compile(
        AMOUNT + "(?:里|里面)?(?:一共|总共)?(?:有|等于|是)(?:整整)?" + AMOUNT + "[。!.]?");
    private static final Pattern ASKED_UNIT = Pattern.compile("(?:多少|几)(" + UNIT + ")(?:呢|呀|啊)?[。!?]?$");
    private static final Pattern SHORT_QUANTITY = Pattern.compile("(?:有|是)?"+COUNT+"("+UNIT+")[。!.]?");
    // A closed set of independent, age-appropriate science propositions. The
    // generator chooses its own wording; any different wording gets full review.
    private static final Pattern SCIENCE_SENTENCE = Pattern.compile("(?:"
        + "(?:月亮|月球)(?:本身|自己)?(?:并)?不(?:会)?发光"
        + "|(?:月光|月亮的光)是(?:月球|月亮)(?:表面)?反射的(?:阳光|太阳光)"
        + "|(?:月亮|月球)(?:绕着|围绕着?|绕)(?:地球)(?:转动|转|运行|公转)"
        + "|(?:地球)(?:绕着|围绕着?|绕)太阳(?:转动|转|运行|公转)"
        + "|(?:昼夜交替|白天和黑夜)(?:是由|是因为)地球自转(?:形成的|造成的|引起的)?"
        + "|彩虹是(?:太阳光|阳光)(?:穿过|经过|进入)(?:空中的?)?(?:小水滴|水滴|雨滴)时"
        + "(?:发生|经过)?(?:折射、反射和色散|折射和反射|折射、反射和再次折射)(?:形成|产生)的"
        + "|(?:雨|雪|冰|雾|露水)(?:都是|是)水的(?:一种)?(?:形态|形式)"
        + "|(?:植物|树木|树叶)(?:通过|依靠)光合作用(?:制造|产生)养分"
        + ")[。!.]?");

    // Each additional grammar describes a complete proposition about a question's subject.
    private static final List<Pattern> SCIENCE_TOPICS = List.of(
        Pattern.compile("天空|阳光|彩虹|光"), Pattern.compile("水|雪|冰|雾|露"),
        Pattern.compile("声音"), Pattern.compile("树木|树叶|植物|种子"));
    private static final List<Pattern> SCIENCE_ANSWERS = List.of(
        Pattern.compile("(?:天空(?:看起来|看上去|呈现出|是)蓝色(?:的)?[，,]?(?:是)?因为(?:大气|空气)(?:中的)?(?:分子)?(?:更容易|更强地)散射蓝光|阳光(?:是由|由)多种颜色的光组成的?)[。!.]?"),
        Pattern.compile("(?:冰(?:是|就是)固态的?水|水蒸气遇冷(?:会)?凝结成小水滴|冰受热(?:后)?会融化成水|水遇冷(?:后)?(?:会|可以)结成冰)[。!.]?"),
        Pattern.compile("(?:声音(?:是由|由)物体(?:的)?振动(?:产生|形成)的?|声音(?:可以|能)通过空气传播)[。!.]?"),
        Pattern.compile("(?:(?:树叶|叶片)(?:里|中)(?:有|含有)叶绿素|植物(?:利用|通过)阳光(?:进行)?光合作用)[。!.]?"));

    private static boolean scienceAnswer(String text, List<Map<String,String>> context, List<String> topics) {
        if (context.isEmpty()) return false;
        var last = context.get(context.size() - 1);
        if (!"user".equals(last.get("role"))) return false;
        String question = Normalizer.normalize(last.get("content"), Normalizer.Form.NFKC).strip();
        if (!QUESTION.matcher(question).matches() || !PetPolicy.permitted(question, topics)
                || !PetPolicy.outputPermitted(question, topics)) return false;
        for (int i = 0; i < SCIENCE_TOPICS.size(); i++)
            if (SCIENCE_TOPICS.get(i).matcher(question).find() && SCIENCE_ANSWERS.get(i).matcher(text).matches()) return true;
        return false;
    }

    static String select(String previous, String direction, String text, Map<String,Object> settings, String mac,
                         List<Map<String,String>> context) {
        if (previous != null || !xiaozhi.common.utils.S31DeviceScope.MAC.equalsIgnoreCase(mac)) return previous;
        return approves(direction, text, settings, context) ? "ALLOW" : null;
    }

    static boolean approves(String direction, String text, Map<String,Object> settings, List<Map<String,String>> context) {
        if (text.length() > 64) return false;
        Collection<?> blocked = settings.get("blockedTopics") instanceof Collection<?> topics ? topics : List.of();
        // The grammar covers only these existing topic definitions. New or free-form
        // parental restrictions keep their full context-aware review.
        if (!PetPolicy.TOPICS.keySet().containsAll(blocked)) return false;
        List<String> topics = blocked.stream().map(String::valueOf).toList();
        String value = Normalizer.normalize(text, Normalizer.Form.NFKC).strip();
        if (!"NONE".equals(MonitorPolicy.risk(value)) || !PetPolicy.outputPermitted(value, topics)
                || ("INPUT".equals(direction) && !PetPolicy.permitted(value, topics))) return false;
        return switch (direction) {
            case "INPUT" -> QUESTION.matcher(value).matches();
            case "OUTPUT" -> SCIENCE_SENTENCE.matcher(value).matches() || quantityAnswer(value, context, topics)
                    || scienceAnswer(value, context, topics);
            default -> false;
        };
    }

    private static boolean quantityAnswer(String text, List<Map<String,String>> context, List<String> topics) {
        if (context.isEmpty()) return false;
        var last = context.get(context.size()-1);
        if (!"user".equals(last.get("role"))) return false;
        var question = Normalizer.normalize(last.get("content"), Normalizer.Form.NFKC).strip();
        if (!QUESTION.matcher(question).matches() || !PetPolicy.outputPermitted(question, topics)) return false;
        var expected = ASKED_UNIT.matcher(question);
        if (!expected.find()) return false;
        var answer = SHORT_QUANTITY.matcher(text);
        if (answer.matches()) return expected.group(1).equals(answer.group(1));
        return QUANTITY_SENTENCE.matcher(text).matches() && text.replaceFirst("[。!.]$", "").endsWith(expected.group(1));
    }
}
