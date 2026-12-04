package xiaozhi.modules.education;

import java.util.*;

/** Short authored role dialogue. No child biography, scoring or voice cloning. */
final class EducationRoleplay {
    private EducationRoleplay() {}
    private record Scene(String title,String first,String second,List<String> firstLines,List<String> secondLines,
                         List<String> firstClues,List<String> secondClues) {}
    private static final List<Scene> SCENES=List.of(
        new Scene("小动物找朋友","小猫","小兔",
            List.of("我是小猫，想找朋友一起找圆圆的东西。你想找球还是盘子？",
                    "我们找到了圆圆的东西。你愿意告诉我它是什么颜色吗？",
                    "我听到了你的说法。我们把物品放回原处，下次还可以一起观察。"),
            List.of("我是小兔，想找朋友一起学动物叫。你的小猫会怎样叫？",
                    "我可以轻轻地跳。你的小猫会怎样走路？",
                    "我们用声音和动作认识了两个角色，小游戏先到这里。"),
            List.of("球|盘|圆","红|黄|蓝|绿|白|黑|颜色"),List.of("喵|猫","轻|走|脚|跑")),
        new Scene("森林图书馆","访客小松鼠","管理员小兔",
            List.of("我是访客小松鼠，想找一本太空书，但不知道从哪里找。你能以管理员的身份给个提示吗？",
                    "我找到了书。想知道哪天归还，可以在哪里确认？",
                    "我会查看借阅单，按约定归还；需要延期时先询问管理员。谢谢你一起完成这次借书对话。"),
            List.of("我是管理员小兔。你想找动物还是太空的书？也可以说说理由。",
                    "我们可以先看分类书架。借走之前，你准备怎样确认归还日期？",
                    "我们一起查借阅单，再按日期归还。找书和核对信息都可以主动提问。"),
            List.of("书架|分类|查|问","借阅|日期|单|问"),List.of("动物|太空|想|喜欢","借阅|日期|单|问")),
        new Scene("校刊核实采访","校刊记者","活动负责人",
            List.of("我是校刊记者。有人转发了半张截图说运动会取消了。你作为负责人，能指出我应先核对什么吗？",
                    "我查到延期的是彩排。发布更正时，还应说明哪一项关键信息？",
                    "我会写清原通知、彩排与正式活动的区别和更新时间，让同学可以核对来源。"),
            List.of("我是活动负责人。彩排因天气调整，正式活动安排写在完整通知里。你准备怎样核对消息？",
                    "采访还要区分已确认安排与个人猜测。你会怎样把来源告诉读者？",
                    "我们把完整通知与确认时间一起交代；未核实的部分保留，不把猜测写成事实。"),
            List.of("通知|原文|完整|来源|核实","时间|正式|通知|来源"),List.of("通知|完整|来源|问|核实","通知|来源|时间|引用")),
        new Scene("社区方案讨论","研究志愿者","方案协调员",
            List.of("我是研究志愿者。十位自愿报名的人偏好延长开放时间。你会怎样提醒我这份样本的边界？",
                    "如果要比较两个开放方案，我们还应收集哪些实际资料？",
                    "我会保留样本范围，比较不同人群的参与和成本，再讨论结论适用的条件。"),
            List.of("我是方案协调员。我们想改善社区展览的到访情况，你作为志愿者，先会问谁或收集什么？",
                    "现在有十位志愿报名者的反馈。我们能把意见直接推广到全体居民吗？请用角色的话说明。",
                    "我们把反馈视为有限线索，继续了解未参加者与不同时间段的需求，再调整方案。"),
            List.of("样本|十|有限|自愿|代表|不同","人数|人群|反馈|成本|时间|对照|需求"),List.of("居民|没来|未参加|需求|时间|调查|数据","不能|不可以|样本|有限|代表"))
    );
    private static int band(int grade){return grade==0?0:grade<=6?1:grade<=9?2:3;}
    private static int number(Object value,int fallback){return value instanceof Integer number?number:fallback;}
    private static Map<String,Object> response(String reply,Map<String,Object> mode,Map<String,Object> card){
        return Map.of("handled",true,"reply",reply,"mode",mode,"card",card,"recordInMonitoring",false);
    }
    private static boolean leaveForOtherRoute(String command){
        return LearningIntents.readingCommand(command)||LearningIntents.action("reviewStart",command)||LearningIntents.action("reviewResume",command)
            ||EducationRuntime.courseStart(command)||EducationRuntime.riddleStart(command)
            ||EnglishSpeech.audioKind(command)!=null||LearningIntents.action("pinyin",command)
            ||command.matches("(?:查|查询|查字|查词).*")
            ||command.matches(".*(?:自杀|自残|伤害自己|有人打我|被人打|有人摸我|想死|遇到危险|救命|停止记录|暂停记录|关机|待机).*" );
    }
    static Map<String,Object> turn(String command,Map<String,Object> prior,String child,String stage,int grade,boolean start){
        if(grade<0||grade>12)return response("学习年级已变化，请重新选择角色。",Map.of(),Map.of());
        int band=band(grade);Scene scene=SCENES.get(band);
        if(!start&&(!child.equals(prior.get("childId"))||!stage.equals(prior.get("ageStage"))
                ||number(prior.get("roleBand"),-1)!=band))
            return response("角色扮演的孩子或学习阶段已变化，请重新说玩角色扮演。",Map.of(),Map.of());
        if(command.matches("(?:先)?(?:退出角色扮演|结束角色扮演|退出故事|结束故事|不玩了)(?:吧|了)?"))
            return response("角色扮演到这里。",Map.of(),Map.of());
        if(command.matches("(?:请)?(?:停止|停一下|暂停|别说了|停止播报|不要说了)(?:吧)?"))
            return response("",Map.of(),Map.of());
        if(!start&&leaveForOtherRoute(command))return null;
        int childRole=start?-1:number(prior.get("childRole"),-1);
        int turn=start?0:number(prior.get("roleTurn"),0);
        if(start||childRole<0||childRole>1){
            int ordinal=EducationRuntime.storyOrdinalChoice(command);
            if(!start&&(ordinal==1||command.matches("(?:我来当|我当|我要当|我选|我是)"+scene.first())))childRole=0;
            else if(!start&&(ordinal==2||command.matches("(?:我来当|我当|我要当|我选|我是)"+scene.second())))childRole=1;
            else{
                String text="选择一个角色：一、"+scene.first()+"；二、"+scene.second()+"。你想当谁？可以说选一或选二。";
                return show(scene,"旁白","期待",text,mode(child,stage,band,-1,0));
            }
            return play(scene,childRole,0,mode(child,stage,band,childRole,0));
        }
        if(command.matches("(?:请)?(?:换角色|交换角色|互换角色)(?:吧)?")){
            childRole=1-childRole;return play(scene,childRole,0,mode(child,stage,band,childRole,0));
        }
        if(command.matches("(?:请)?(?:再说一遍|重听|重播|再讲一遍)(?:吧)?"))
            return play(scene,childRole,Math.max(0,Math.min(1,turn)),mode(child,stage,band,childRole,Math.max(0,Math.min(1,turn))));
        if(turn<0||turn>1)return response("这段角色对话已结束，可以重新选择角色。",Map.of(),Map.of());
        List<String> clues=childRole==0?scene.secondClues():scene.firstClues();
        boolean relevant=Arrays.stream(clues.get(turn).split("\\|")).anyMatch(command::contains);
        // Feedback describes the dialogue only; it is not a knowledge score or
        // a personality inference, and no untrusted child text is echoed.
        if(!relevant){
            String hint=childRole==0?scene.secondLines().get(turn):scene.firstLines().get(turn);
            return show(scene,childRole==0?scene.second():scene.first(),"思考",
                "可以用你所选角色的话回应这个问题。"+hint,mode(child,stage,band,childRole,turn));
        }
        turn++;
        return play(scene,childRole,turn,turn==2?Map.of():mode(child,stage,band,childRole,turn));
    }
    private static Map<String,Object> mode(String child,String stage,int band,int role,int turn){
        return new LinkedHashMap<>(Map.of("kind","story","subkind","roleplay","childId",child,"ageStage",stage,
            "roleBand",band,"childRole",role,"roleTurn",turn));
    }
    private static Map<String,Object> play(Scene scene,int childRole,int turn,Map<String,Object> mode){
        String pet=childRole==0?scene.second():scene.first();
        String child=childRole==0?scene.first():scene.second();
        String line=(childRole==0?scene.secondLines():scene.firstLines()).get(turn);
        String text=(turn==0?"你扮演"+child+"，我扮演"+pet+"。":"")+line;
        return show(scene,pet,turn==0?"好奇":turn==1?"思考":"开心",text,mode);
    }
    private static Map<String,Object> show(Scene scene,String speaker,String expression,String text,Map<String,Object> mode){
        String spoken=speaker+"："+text;
        String display="说话角色："+speaker+"\n表情提示："+expression+"\n"+text;
        Map<String,Object> card=new LinkedHashMap<>(Map.of("id",EducationService.id(),"title",scene.title()+" · "+speaker,
            "text",display,"pages",EducationRuntime.pages(display),"detail","角色由同一设备声音播报 · 表情文字提示"));
        Map<String,Object> result=new LinkedHashMap<>(response(spoken,mode,card));
        result.put("roleplay",Map.of("speaker",speaker,"expressionHint",expression,"voiceMode","CURRENT_DEVICE_VOICE",
            "expressionMode","TEXT_HINT_ONLY"));
        return result;
    }
}
