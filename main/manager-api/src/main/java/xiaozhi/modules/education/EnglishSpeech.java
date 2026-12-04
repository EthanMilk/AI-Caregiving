package xiaozhi.modules.education;

import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** A learning question may include both the English word and its Chinese meaning. */
public final class EnglishSpeech {
    private EnglishSpeech() {}

    public record Query(String word, String audioKind) {}
    public record MeaningQuery(String meaning, String audioKind, boolean explicitEnglish) {}

    public static MeaningQuery meaningQuestion(String text) {
        String command = LearningIntents.normalize(text).replaceAll("[\\s，,。.!！?？、]+", "")
            .replaceFirst("^(?:不是我说的是|不是我是说|不是是|我说的是|我是说)", "")
            .replaceFirst("(?:呢|呀|啊|吧|吗|来着)$", "");
        if (audioKind(text) != null) return null;
        var languageFirst=Pattern.compile("^(?:用)?(?:英文|英语)(?:读|说|拼读|拼写)([\\u4e00-\\u9fff]{1,16})$").matcher(command);
        if(languageFirst.matches())return new MeaningQuery(languageFirst.group(1),command.contains("拼写")?"spell":command.contains("拼读")?"phonics":"word",true);
        if (command.matches("^(?:请)?(?:不要|不用|别|不是|不想).*") || command.matches(".*(?:音量|亮度|摄像头|待机|关机).*")) return null;
        var namedFirst = Pattern.compile("^(?:请)?(?:帮我)?(?:英文|英语)(?:单词)?([\\u4e00-\\u9fff]{1,16}?)(?:怎么|如何)(拼写|拼读|发音|写|读|说)$").matcher(command);
        if (namedFirst.matches()) {
            String kind = switch (namedFirst.group(2)) {
                case "拼写", "写" -> "spell";
                case "拼读" -> "phonics";
                default -> "word";
            };
            return new MeaningQuery(namedFirst.group(1), kind, true);
        }
        var explicit = Pattern.compile("^(?:请)?(?:帮我)?([\\u4e00-\\u9fff]{1,16}?)(?:(?:的|用)(?:英文|英{1,2}语)(?:单词)?|的单词)(?:怎么|如何)(拼写|拼读|拼毒|发音|写|读|说)$").matcher(command);
        var implicit = Pattern.compile("^(?:请)?(?:帮我)?([\\u4e00-\\u9fff]{1,12}?)(?:怎么|如何)(拼写|拼读|拼毒|说|读|发音)$").matcher(command);
        boolean namedLanguage = explicit.matches();
        if (!namedLanguage && !implicit.matches()) return null;
        var match = namedLanguage ? explicit : implicit;
        String meaning = match.group(1);
        // Only collapse a repeated identical word, not an arbitrary phrase.
        String[] repeats = meaning.split("的", -1);
        for (String repeated : repeats) if (!repeated.equals(repeats[0])) return null;
        meaning = repeats[0];
        if (!namedLanguage && meaning.endsWith("字")) return null;
        if (namedLanguage && meaning.length() > 1 && meaning.endsWith("字")) meaning = meaning.substring(0, meaning.length()-1);
        if (meaning.matches("([\\u4e00-\\u9fff])\\1")) meaning = meaning.substring(0,1);
        String kind = switch (match.group(2)) {
            case "拼读", "拼毒" -> "phonics";
            case "拼写", "写" -> "spell";
            default -> "word";
        };
        return new MeaningQuery(meaning, kind, namedLanguage);
    }

    public static String diagramKind(String text) {
        String command=text.replaceAll("[\\s，,。.!！?？、]+", "");
        if(!command.matches("(?:请)?(?:给我)?(?:显示|展示|看看|看|有没有|有|能不能显示|可以显示)?(?:这个单词的|这个字的)?(?:图示卡片|图示|拼写图|拼读图|笔顺图|图)(?:吗|呢|吧)?"))return null;
        return command.contains("拼写图")?"spell":command.contains("拼读图")?"phonics":command.contains("笔顺图")?"steps":"overview";
    }

    private static final Pattern WORD = Pattern.compile("(?<![a-zA-Z])([a-zA-Z]+(?:['’-][a-zA-Z]+)*(?: +[a-zA-Z]+(?:['’-][a-zA-Z]+)*)*)(?![a-zA-Z])");
    private static final Pattern INTENT = Pattern.compile(
        "怎么.{0,3}(?:拼写|拼读|发音|读|拼|写)|如何.{0,3}(?:拼写|拼读|发音|读)"
        + "|的(?:拼写|拼读|发音)[。！？?!]*$|听(?:拼写|拼读|发音)"
        + "|(?:拼写|拼读|发音)(?:一下|一遍)|(?:查|查询|查一下).*(?:单词|字母|英语|英文)");
    private static final Set<String> SHORT_NON_LOOKUP = Set.of(
        "好", "好的", "好吧", "嗯", "嗯嗯", "哦", "啊", "是", "是的", "对", "对的", "不", "别", "不要", "不是", "不对", "没错",
        "谢谢", "再见", "你好", "嗨", "待机", "待机吧", "关机", "关机吧", "停", "停下", "停一下", "暂停", "继续", "别说了", "摄像头", "音量", "亮度");
    public static boolean englishChatWord(String word) {
        return Set.of("hi","hey","hello","yes","yep","yeah","no","nope","ok","okay","bye","thanks").contains(word.toLowerCase(Locale.ROOT));
    }

    public static boolean ambiguousShortWord(String command) {
        if (audioKind(command) != null || diagramKind(command) != null || confirms(command, "")) return false;
        String word=EducationWords.normalize(command);
        var mixed=Pattern.compile("^([a-zA-Z][a-zA-Z'’-]{2,63})[\\u4e00-\\u9fff]{1,2}$").matcher(command);
        return (command.matches("[\\u4e00-\\u9fff]{1,3}") && !SHORT_NON_LOOKUP.contains(command))
            || (EducationWords.single(word) && word.length()>=2 && !englishChatWord(word))
            || (mixed.matches() && EducationWords.single(mixed.group(1)) && !englishChatWord(mixed.group(1)));
    }

    public static String audioKind(String text) {
        String command = LearningIntents.normalize(text).replaceAll("[\\s，,。.!！?？、]+", "")
            .replaceFirst("^(?:请|帮我|再|先){0,2}", "").replaceFirst("(?:吧|好吗|可以吗)$", "");
        for (var item : Map.of("spell", "拼写", "phonics", "(?:拼读|听读)", "word", "(?:发音|读)").entrySet()) {
            if (command.matches("(?:这个单词|这个词|它)?的?(?:怎么|如何)" + item.getValue())) return item.getKey();
        }
        if (command.matches("(?:听(?:一下)?)?拼写(?:一下|一遍)?")) return "spell";
        if (command.matches("(?:听(?:一下)?)?(?:拼读|听读)(?:一下|一遍)?")) return "phonics";
        if (command.matches("(?:听(?:一下)?(?:单词)?发音|读(?:一下)?单词)(?:一下|一遍)?")) return "word";
        return null;
    }

    public static boolean confirms(String text, String word) {
        String command = text.replaceAll("[\\s，,。.!！?？、]+", "").toLowerCase(Locale.ROOT);
        if(Set.of("yes","yep","yeah").contains(command))return true;
        return command.matches("(?:嗯|哦)?(?:是|是的|对|对的|没错|好的|嗯嗯|嗯|就是这个)(?:就是这个|就查这个|查这个|没错)?(?:呀|啊)?")
            || command.equals("对就是" + word) || command.equals("是的就是" + word);
    }

    public static boolean validCandidateConfidence(Map<?, ?> candidate) {
        if("BILINGUAL_OPEN".equals(candidate.get("provenance"))&&!candidate.containsKey("confidence")
            &&Boolean.TRUE.equals(candidate.get("requiresConfirmation"))&&bilingualAgreement(candidate))return true;
        if (!(candidate.get("confidence") instanceof Number score)) return false;
        return Double.isFinite(score.doubleValue()) && score.doubleValue() >= 0 && score.doubleValue() <= 1
            && (score.doubleValue() >= .8 || (Boolean.TRUE.equals(candidate.get("requiresConfirmation")) && bilingualAgreement(candidate)));
    }

    public static boolean automaticLookupAllowed(Map<?, ?> candidate) {
        return validCandidateConfidence(candidate) && candidate.get("confidence") instanceof Number score && score.doubleValue() >= .8
            && !Boolean.TRUE.equals(candidate.get("requiresConfirmation")) && bilingualAgreement(candidate);
    }

    public static boolean bilingualAgreement(Map<?, ?> candidate) {
        return candidate.get("verification") instanceof Map<?, ?> proof
            && "qwen3_asr".equals(proof.get("engine"))
            && candidate.get("word") != null && candidate.get("word").equals(proof.get("word"));
    }

    public static boolean explicitLookupCue(String text){
        return LearningIntents.normalize(text).matches("^(?:查一下|查查|查询|查完|查一个|查个|查)(?:英文)?(?:单词|字母)[：:，, ]*.{1,64}?[。！？?!]?$");
    }

    public static Query resolve(String text) {
        text=LearningIntents.normalize(text);
        if (!INTENT.matcher(text).find() || text.matches("^(?:请)?(?:不要|不用|别).*")
            || text.matches(".*(?:音量|亮度|摄像头|待机|关机).*")) return null;
        var matches = WORD.matcher(text);
        String word = null;
        int start=0,end=0;
        while (matches.find()) {
            if (word != null) return null;
            word = EducationWords.normalize(matches.group(1));start=matches.start();end=matches.end();
        }
        if (word == null || !EducationWords.valid(word)) return null;
        String before=text.substring(0,start).replaceAll("[\\s，,、]+", "");
        String after=text.substring(end).replaceAll("[\\s，,、]+", "").replaceFirst("[。.!！?？]+$", "");
        for(String[] quotes:new String[][]{{"“","”"},{"‘","’"},{"\"","\""},{"'","'"}}){
            if(before.endsWith(quotes[0])&&after.startsWith(quotes[1])){
                before=before.substring(0,before.length()-1);after=after.substring(1);break;
            }
        }
        String polite="(?:请)?(?:帮我)?";
        boolean lookup=before.matches(polite+"(?:查一下|查查|查询|查完|查一个|查个|查)(?:英文)?(?:单词|字母)")
            &&after.matches("(?:的?(?:拼写|拼读|发音)|(?:怎么|如何)(?:拼写|拼读|发音|读|拼|写))?");
        boolean question=before.matches(polite+"(?:我想知道|我想听|我想学)?(?:把|将)?(?:英文)?(?:单词|字母)?")
            &&after.matches("[\\u4e00-\\u9fff]{0,6}?(?:的)?(?:(?:怎么|如何)(?:拼写|拼读|发音|读|拼|写)|(?:拼写|拼读|发音)(?:一下|一遍)?)(?:呢|吗|吧)?");
        boolean listening=before.matches(polite+"听(?:一下)?")&&after.matches("的?(?:拼写|拼读|发音)(?:一下|一遍)?");
        if(!lookup&&!question&&!listening)return null;
        String kind = (text.contains("拼读") || text.contains("拼毒")) ? "phonics"
            : text.matches(".*(?:拼写|怎么写|怎么拼|如何拼写).*") ? "spell"
            : text.matches(".*(?:发音|怎么读|如何读).*") ? "word" : null;
        return new Query(word, kind);
    }
}
