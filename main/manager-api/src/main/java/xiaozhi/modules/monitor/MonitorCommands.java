package xiaozhi.modules.monitor;

import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Explicit device requests only. Quoted, negated and narrative text is not an action. */
final class MonitorCommands {
    private MonitorCommands() { }
    private static final Pattern FOLLOWUP_SETTING = SpeechIntents.settingPattern("followupSettingPattern");
    private static final Pattern SETTING_CANDIDATE = SpeechIntents.settingPattern("settingCandidatePattern");
    private static final Map<String,String> OTTO_ANIMATIONS = Map.ofEntries(
        Map.entry("待机","neutral"), Map.entry("开心","happy"), Map.entry("大笑","laughing"),
        Map.entry("搞怪","funny"), Map.entry("难过","sad"), Map.entry("生气","angry"),
        Map.entry("哭泣","crying"), Map.entry("爱心","loving"), Map.entry("害羞","embarrassed"),
        Map.entry("惊讶","surprised"), Map.entry("震惊","shocked"), Map.entry("思考","thinking"),
        Map.entry("眨眼","winking"), Map.entry("耍酷","cool"), Map.entry("放松","relaxed"),
        Map.entry("美味","delicious"), Map.entry("亲亲","kissy"), Map.entry("自信","confident"),
        Map.entry("困倦","sleepy"), Map.entry("傻笑","silly"), Map.entry("困惑","confused"));
    static String normalize(String text) {
        return SpeechIntents.normalize(text);
    }
    static boolean quoted(String text) { return SpeechIntents.quoted(text); }
    static boolean stop(String text) {
        return SpeechIntents.standby(text);
    }
    static boolean assent(String text) {
        return !quoted(text) && normalize(text).replaceFirst("^[嗯哦噢喔啊]+", "").matches("(?:好(?:的|呀|啊)?)?(?:我是本人)?(?:那|现在|就)?(?:我们|咱们|我想|我要|我愿意)?(?:开始陪伴|开始聊天|开始聊|开始吧|开始|继续陪伴|继续聊天|继续聊|继续|聊聊|聊一会儿|聊一会|聊会天|说说话|可以开始了|可以开始|我愿意|愿意|我同意|同意|好的|好啊|好呀|好|可以|可以呀)(?:吧|啦|了|呀|啊)?");
    }
    /** Only a leading affirmative clause grants assent; retain the following question. */
    static String assentRemainder(String text) {
        if (assent(text)) return "";
        Matcher m=Pattern.compile("^(.{1,40}?)[，,。！!；;\\s]+(.+)$",Pattern.DOTALL).matcher(text.strip());
        return m.matches() && assent(m.group(1)) ? m.group(2).strip() : null;
    }
    static boolean declineAssent(String text) {
        return !quoted(text) && normalize(text).matches("(?:我)?(?:不愿意|不同意|不用了|不可以)(?:了|吧)?");
    }
    static boolean interrupt(String text) {
        return SpeechIntents.pause(text);
    }
    static String afterInterruption(String text) {
        if(quoted(text)) return text;
        String candidate=text.strip();
        Matcher m=Pattern.compile("^(.{1,30}?)[，,。！!？?；;\\s]+(.+)$",Pattern.DOTALL).matcher(candidate);
        if(m.matches() && interrupt(m.group(1))) return m.group(2).strip();
        // ASR may omit a comma. Strip only when an explicit device request
        // follows, never a negation or a story mentioning an instruction.
        String compact=normalize(candidate);
        for(int cut=1;cut<Math.min(31,compact.length());cut++) {
            String next=compact.substring(cut);
            if(interrupt(compact.substring(0,cut))
                    && (device(next)!=null || stop(next) || FOLLOWUP_SETTING.matcher(next).matches())) return next;
        }
        return text;
    }
    static boolean pause(String text) {
        return !quoted(text) && normalize(text).matches("(?:先|我想|我要)?(?:停止记录|暂停记录|暂停观察|停止观察|不要记录|别记录|不记录|退出陪伴)(?:了|吧|一下)?");
    }
    static boolean identityChange(String text) {
        if(quoted(text)) return false;
        String s=normalize(text);
        return s.matches("(?:我)?(?:不是本人|不是刚才那个人|换个人|换人聊|换我来聊)(?:了|吧)?")
            || s.matches("(?:现在)?我是(?:孩子的)?(?:爸爸|妈妈|家长|监护人)(?:(?:换我|我来|代孩子).*)?")
            || s.matches("(?:现在)?换(?:爸爸|妈妈|家长|监护人)(?:来聊|说话|来试试)(?:了|吧)?");
    }
    static Map<String,Object> device(String text, Object controlContext) {
        if(quoted(text)) return null;
        String normalized=normalize(text);
        // A user may retry before endpointing finishes. Collapse only exact
        // repetitions of idempotent settings/readbacks, never relative deltas.
        if(normalized.length()<=160)
            for(String compact:new String[]{text.strip().replaceAll("[，,。！!？?、\\s]", ""),normalized})
                for(int repeats=2;repeats<=3;repeats++) {
                    if(compact.length()%repeats!=0) continue;
                    String part=compact.substring(0,compact.length()/repeats);
                    if(part.isEmpty() || !part.repeat(repeats).equals(compact)) continue;
                    if(part.matches("(?:百分之)?[0-9一二两三四五六七八九十百零〇]+(?:%|％)?")) continue;
                    var action=deviceSingle(part,controlContext);
                    if(action==null) continue;
                    String kind=action.get("kind").toString();
                    if(java.util.Set.of("VOLUME","BRIGHTNESS","VOLUME_READ","BRIGHTNESS_READ","INFO").contains(kind)) return action;
                    if("CHASSIS_MOVE".equals(kind)) return Map.of("kind","INFO","reply","听到了重复的移动口令，这次没有执行。请只说一次前进、后退或转向。");
                    if(kind.endsWith("DELTA")) return Map.of("kind","INFO","reply","听到了重复的调节，请直接说一个目标百分比。");
                }
        // Only read-only queries permit one noisy character between two
        // complete identical questions. No write can use this tolerance.
        Matcher repeatedRead=Pattern.compile("((?:现在的?|当前的?)?(?:音量|声音|屏幕亮度|亮度)(?:是|有)?多少)[\\p{IsHan}]?\\1").matcher(normalized);
        if(repeatedRead.matches()) {
            var action=device(repeatedRead.group(1));
            if(action!=null && action.get("kind").toString().endsWith("READ")) return action;
        }
        var action=deviceSingle(text,controlContext);
        if(action!=null) return action;
        if(normalized.length()<=160
                && !normalized.matches("^(?:我的答案是|我喜欢|我一般|我平时|昨天|刚才|以前|我之前|我已经|他让|她让).*")
                && !normalized.matches(".*(?:不要|不用|不想|别|他说|她说|故事|如果|怎么|为什么|意思|吗).*")) {
            Matcher numericSetting=SETTING_CANDIDATE.matcher(normalized);
            if(numericSetting.find()) return Map.of("kind","INFO","reply","这句调节指令还不够清楚，暂时没有执行。请完整说把音量调到百分之六十，或把屏幕亮度调到百分之六十。");
        }
        return null;
    }
    private static Map<String,Object> deviceSingle(String text, Object controlContext) {
        var explicit=device(text);
        if(explicit!=null || quoted(text)) return explicit;
        String kind=controlContext instanceof String s && java.util.Set.of("VOLUME","BRIGHTNESS").contains(s) ? s : null;
        if(controlContext instanceof Map<?,?> context && context.size()==2 && Boolean.TRUE.equals(context.get("valueRequested"))
                && ("VOLUME".equals(context.get("kind")) || "BRIGHTNESS".equals(context.get("kind")))) {
            kind=context.get("kind").toString();
            Matcher value=Pattern.compile("(?:百分之)?([0-9一二两三四五六七八九十百零〇]+)(?:%|％)?(?:吧)?").matcher(normalize(text));
            if(value.matches()) {
                String number=value.group(1);
                if(!number.matches("[0-9]+|[零〇一二两三四五六七八九]{1,3}|[一二两三四五六七八九]?十[一二三四五六七八九]?|一?百"))
                    return Map.of("kind","INFO","reply","这个数值还不明确，请使用零到一百之间的目标值。");
                return setting(kind,number);
            }
        }
        Matcher followup=FOLLOWUP_SETTING.matcher(normalize(text));
        if(!followup.matches()) return null;
        if(kind!=null) return setting(kind,followup.group(1));
        return Map.of("kind","INFO","reply","请完整告诉我要调哪一项，例如把音量调到这个百分比，或把屏幕亮度调到这个百分比。这次还没有执行调节。");
    }
    static Map<String,Object> device(String text) {
        if(quoted(text)) return null;
        String s=normalize(text).replaceFirst("^(把)?你的(?=(?:声音|音量|屏幕|摄像头|相机))", "$1");
        var motion=chassisMotion(text,s);
        if(motion!=null) return motion;
        Map<String,Object> animation=animation(s);
        if(animation!=null) return animation;
        var absolute=SpeechIntents.absolute(text);
        if(absolute!=null) return absolute;
        Matcher m;
        if(s.matches("(?:把)?(?:声音|音量)(?:(?:调|开|放)?(?:大|高)|提高|增大|增加)(?:一点|一些|点|些)?(?:吧)?")
            || s.matches("(?:调高|调大|提高|增大|增加)(?:一点|一些|点|些)?(?:声音|音量)(?:一点|一些|点|些)?(?:吧)?")
            || s.matches("大声(?:一点|点)?(?:吧)?") || s.matches("(?:你的)?(?:声音|音量)太小(?:了)?")) return Map.of("kind","VOLUME_DELTA","delta",10);
        if(s.matches("(?:把)?(?:声音|音量)(?:(?:调|关|放)?(?:小|低)|降低|减小|减少)(?:一点|一些|点|些)?(?:吧)?")
            || s.matches("(?:调低|调小|降低|减小|减少)(?:一点|一些|点|些)?(?:声音|音量)(?:一点|一些|点|些)?(?:吧)?")
            || s.matches("小声(?:一点|点)?(?:吧)?") || s.matches("(?:你的)?(?:声音|音量)太大(?:了)?")) return Map.of("kind","VOLUME_DELTA","delta",-10);
        if(s.matches("(?:把)?(?:屏幕|亮度)(?:调)?亮(?:一点|点|一些)(?:吧)?")) return Map.of("kind","BRIGHTNESS_DELTA","delta",10);
        if(s.matches("(?:把)?(?:屏幕|亮度)(?:调)?暗(?:一点|点|一些)(?:吧)?")) return Map.of("kind","BRIGHTNESS_DELTA","delta",-10);
        if(s.matches("(?:现在的?|当前的?)?(?:音量|声音)(?:是|有)?多少")) return Map.of("kind","VOLUME_READ");
        if(s.matches("(?:现在的?|当前的?)?(?:屏幕)?亮度(?:是|有)?多少")) return Map.of("kind","BRIGHTNESS_READ");
        if(s.matches("(?:调整|调节|设置)(?:音量|声音)(?:吧)?")) return Map.of("kind","VOLUME_READ","askValue",true);
        if(s.matches("(?:调整|调节|设置)(?:屏幕)?亮度(?:吧)?")) return Map.of("kind","BRIGHTNESS_READ","askValue",true);
        if(s.matches("(?:切换到|切换成|改成|打开|使用)(?:深色|暗色|黑色|夜间)(?:主题|模式)(?:吧)?")) return Map.of("kind","THEME","theme","dark");
        if(s.matches("(?:切换到|切换成|改成|打开|使用)(?:浅色|亮色|白色|日间)(?:主题|模式)(?:吧)?")) return Map.of("kind","THEME","theme","light");
        m=Pattern.compile("(?:把)?灯光(?:效果|模式)?(?:切换到|调到|设置为|改成)([1-6一二三四五六])(?:号)?(?:吧)?").matcher(s);
        if(m.matches()) return Map.of("kind","LIGHT_MODE","value",number(m.group(1)));
        if(s.matches("(?:打开|开启|启动)(?:一下)?(?:摄像头|相机)(?:(?:看看|看一下).{1,60}|吧)?") || s.matches("(?:把)?(?:摄像头|相机)(?:打开|开启|启动)(?:(?:看看|看一下).{1,60}|吧)?") || s.matches("拍(?:一张|张|个)?(?:照片|照)(?:片)?(?:吧)?")
            || s.matches("(?:看看|看一下)(?:我手里|我面前|镜头前|眼前|前面|这里|这)(?:的)?(?:东西|物品|有什么|是什么|是什么东西|是什么物品)(?:吧)?"))
            return Map.of("kind","CAMERA","question","请客观描述镜头前的主要物品和可见文字。");
        if(s.matches("(?:看看|看一下|识别一下|识别)(?:这个东西|这个物品|这张图|这张照片|镜头前|面前|我手里).{0,60}"))
            return Map.of("kind","CAMERA","question",text.strip());
        if(s.matches("(?:关闭|关掉|停止)(?:摄像头|相机|实时视频|视频预览|连续预览)(?:吧)?") || s.matches("(?:把)?(?:摄像头|相机)(?:关闭|关掉|停止)(?:吧)?")) return Map.of("kind","CAMERA_STOP");
        if(s.matches("(?:实时|连续)(?:打开|开启|启动)(?:摄像头|相机)(?:吧)?")
            || s.matches("(?:打开|开启|启动)(?:实时|连续)(?:摄像头|相机)(?:吧)?")
            || s.matches("(?:打开|开启)(?:实时视频|视频预览|连续预览)(?:吧)?"))
            return Map.of("kind","CAMERA","previewMode","live","question","本地摄像头连续预览，不调用图像识别。");
        if(s.matches("(?:打开|开启)视频监控(?:吧)?")) return Map.of("kind","INFO","reply","当前没有视频监控或录像功能。");
        if(s.matches("(?:重启|重新启动)(?:设备|一下)?(?:吧)?")) return Map.of("kind","INFO","reply","重启设备请由家长在管理页面操作；你可以说待机来结束聊天。");
        return null;
    }
    private static Map<String,Object> chassisMotion(String text,String normalized) {
        // Movement requires one complete explicit request. Never turn questions,
        // quoted dialogue or a person's wish to "move forward" into motor output.
        String raw=text.strip().replaceAll("[，,。！!？?、\\s]", "");
        if(raw.matches(".*(?:不要|不用|不许|不准|不能|不想|别|吗|能不能|可不可以|是否|怎么|为什么|什么意思|他说|她说|故事|如果).*")) return null;
        if(raw.matches("^(?:我|我们|咱们)(?:想|要|想要)?.*")
                && !raw.matches(".*(?:让|叫)(?:你|底座|机器人|宠物|元崽|元仔).*")) return null;
        Matcher move=Pattern.compile("(?:(?:让|叫)?(?:你|底座|机器人|宠物|元崽|元仔))?(?:先)?"
                +"(前进|往前走|向前走|往前移动|向前移动|后退|往后走|向后走|往后移动|向后移动|左转|向左转|往左转|右转|向右转|往右转)"
                +"(?:一下|一点点|一点|一小步)?(?:吧)?").matcher(normalized);
        if(!move.matches()) return null;
        String direction=switch(move.group(1)) {
            case "前进","往前走","向前走","往前移动","向前移动" -> "FORWARD";
            case "后退","往后走","向后走","往后移动","向后移动" -> "BACKWARD";
            case "左转","向左转","往左转" -> "LEFT";
            default -> "RIGHT";
        };
        return Map.of("kind","CHASSIS_MOVE","direction",direction);
    }
    private static Map<String,Object> animation(String text) {
        if(text.matches("(?:恢复|切回)(?:自动|默认)表情(?:吧|一下)?")
            || text.matches("(?:停止|退出)表情预览(?:吧|一下)?")) return Map.of("kind","ANIMATION_RESET");
        Matcher m=Pattern.compile("(播放|显示|切换到|切换成|换成|做个|做一个|来个|来一个)?(深色|声色|暗色|黑色|浅色|亮色|白色)?(?:的)?(.+?)(表情|动画)?(?:一下|吧)?").matcher(text);
        if(!m.matches() || (m.group(1)==null && m.group(2)==null && m.group(4)==null)) return null;
        String id=OTTO_ANIMATIONS.get(m.group(3));
        if(id==null) return null;
        // ASR's “声色” is accepted only inside this complete, explicit animation request.
        boolean dark=m.group(2)!=null && java.util.Set.of("深色","声色","暗色","黑色").contains(m.group(2));
        return Map.of("kind","ANIMATION","animation",(dark?"dark_":"")+id);
    }
    private static Map<String,Object> setting(String kind,String value) {
        int n=number(value);
        return n<0 || n>100 ? Map.of("kind","INFO","reply","请使用零到一百之间的数值。") : Map.of("kind",kind,"value",n);
    }
    private static int number(String value) {
        return SpeechIntents.number(value);
    }
}
