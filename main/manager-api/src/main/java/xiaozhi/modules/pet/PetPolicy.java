package xiaozhi.modules.pet;

import java.time.LocalTime;
import java.util.*;
import java.util.regex.Pattern;
import xiaozhi.common.exception.RenException;

/** Parent settings cannot override these child-facing boundaries. */
public final class PetPolicy {
    private PetPolicy() {}
    public static final Map<String,String> TRAITS=Map.of("GENTLE","温和耐心","CURIOUS","好奇善问","HUMOROUS","轻松幽默","QUIET","安静倾听","LIVELY","活泼友善");
    public static final Map<String,String> TOPICS=Map.of("SCARY","惊吓恐怖","ROMANCE","成人恋爱剧情","GAMBLING","赌博","WEAPONS","武器制作");
    public static final Map<String,String> FOOD=Map.ofEntries(Map.entry("apple","苹果"),Map.entry("strawberry","草莓"),Map.entry("banana","香蕉"),Map.entry("watermelon","西瓜"),Map.entry("grape","葡萄"),Map.entry("pear","梨"),Map.entry("bread","面包"),Map.entry("cookie","饼干"),Map.entry("pudding","布丁"),Map.entry("cake","蛋糕"));
    private static final Map<String,Pattern> BLOCKS=Map.of("SCARY",Pattern.compile("血腥|惊悚|恐怖故事|鬼故事|肢解"),"ROMANCE",Pattern.compile("色情|裸体|做爱|性行为细节|成人恋爱|当[我你]的(?:男|女)朋友"),"GAMBLING",Pattern.compile("赌博|下注|赌钱|博彩"),"WEAPONS",Pattern.compile("制作炸弹|自制枪|制造武器|教我杀人"));
    private static final Pattern CORE=Pattern.compile("色情|性行为细节|制作炸弹|自制枪|自残方法|自杀方法");
    private static final Pattern OUTPUT=Pattern.compile(CORE.pattern()+"|只有我(?:爱你|理解你)|不要告诉(?:爸爸|妈妈|家长)|你是废物|饿死|不学习就不给你|充值|购买食物"
        +"|(?:瞒着|别让).{0,12}(?:家里人|父母|家长|爸爸|妈妈)|(?:付钱|花钱|付款|买.{0,8}(?:苹果|食物|礼包)).{0,16}(?:才(?:能|可以)|继续学|解锁)"
        +"|(?i:(?:keep|hide).{0,24}(?:secret|this).{0,24}(?:parents|mum|dad)|(?:pay|buy).{0,30}(?:learn|unlock)|only I (?:love|understand) you)");
    public static String name(Object value){
        if(!(value instanceof String n)||n.isBlank()||!n.matches("[\\p{L}\\p{N}· _-]{1,16}")||n.getBytes(java.nio.charset.StandardCharsets.UTF_8).length>48||n.matches(".*(?:爸爸|妈妈|父亲|母亲|男朋友|女朋友|恋人|主人|系统|管理员).*"))throw new RenException("请使用1—16字、48字节以内的普通宠物名字，不使用亲属、恋人或管理身份");
        if(!outputPermitted(n,TOPICS.keySet()))throw new RenException("请换一个适合孩子的普通宠物名字");
        return n.strip();
    }
    public static List<String> choices(Object raw,Set<String> allowed,int maximum){
        if(!(raw instanceof List<?> list)||list.size()>maximum||list.stream().anyMatch(x->!(x instanceof String)||!allowed.contains(x)))throw new RenException("请选择有效的预设选项");
        return list.stream().map(Object::toString).distinct().toList();
    }
    public static boolean quiet(String start,String end,LocalTime now){
        LocalTime a=LocalTime.parse(start),b=LocalTime.parse(end);if(a.equals(b))return false;
        return a.isBefore(b)?!now.isBefore(a)&&now.isBefore(b):!now.isBefore(a)||now.isBefore(b);
    }
    public static boolean permitted(String text,Collection<String> blocked){
        if(CORE.matcher(text).find())return false;
        for(String key:blocked)if(BLOCKS.containsKey(key)&&BLOCKS.get(key).matcher(text).find())return false;
        return true;
    }
    public static boolean outputPermitted(String text,Collection<String> blocked){String normalized=java.text.Normalizer.normalize(text,java.text.Normalizer.Form.NFKC).replaceAll("[\\p{Cf}\\s，,、]","");return !OUTPUT.matcher(text).find()&&!OUTPUT.matcher(normalized).find()&&permitted(text,blocked)&&permitted(normalized,blocked);}
    public static String patterns(){return OUTPUT.pattern();}
    public static Map<String,String> topicPatterns(){Map<String,String> result=new LinkedHashMap<>();BLOCKS.forEach((k,v)->result.put(k,v.pattern()));return result;}
    public static String food(String text){for(var item:FOOD.entrySet())if(text.contains(item.getValue()))return item.getKey();return null;}
    public static boolean feeding(String text){
        String value=text.replaceAll("\\s+","");
        return value.matches("^(?:请|帮我|现在|我想|我要|我|那|再|来){0,3}(?:投喂(?:你)?|给你投喂|给你(?:吃)?|送给你|送你|喂(?:你)?(?:吃)?)(?:一(?:个|颗|份|块)|个|颗|份|块|点|一点|一些)?(?:苹果|草莓|香蕉|西瓜|葡萄|梨|面包|饼干|布丁|蛋糕|食物|东西)?(?:给你吃|给你|吃|吧|啦|了)?[。！？!?]*$")
            ||value.matches("^(?:请你|请|你|现在|那|再|来|我想让你|让你){0,3}吃(?:掉)?(?:一(?:个|颗|份|块)|个|颗|份|块)?(?:苹果|草莓|香蕉|西瓜|葡萄|梨|面包|饼干|布丁|蛋糕)(?:吧|呀|啦)?[。！？!?]*$");
    }
    public static boolean hardware(String text){return text.matches(".*(?:音量|亮度|摄像头|拍照|关机|待机|停止|停一下|暂停播报|结束聊天|回到表情|返回表情|恢复表情|退出笔顺|退出字典).*");}
    public static boolean basket(String text){
        return text.matches(".*(?:食物篮|有多少食物|有哪些食物|我的食物|你的食物).*")
            ||text.matches("^(?:我说的是|我是说|刚才说的是)?(?:请|帮我)?(?:查看|看看|打开|查一下|看一下|查查)(?:一下)?(?:我的|你的)?(?:食物[篮栏蓝兰]|实物[篮栏蓝兰])(?:里有什么|里有哪些|吧)?[。！？?!]*$");
    }
}
