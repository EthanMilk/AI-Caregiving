package xiaozhi.modules.education;

import java.util.*;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/** Interpret a spelling question without globally rewriting homophones in conversation. */
@Component
@RequiredArgsConstructor
public class EducationSpeech {
    private final EducationCatalog catalog;
    public record Query(String character,boolean usedContext,String clarification) {}
    private boolean sameSound(String a,String b){
        if(a.equals(b))return true;
        try{
            var left=catalog.localCharacterPronunciation(a);
            var right=catalog.localCharacterPronunciation(b);
            return left.stream().anyMatch(right::contains);
        }catch(RuntimeException ignored){return false;}
    }
    public Query resolve(String original,String current,boolean awaiting){
        if(EnglishSpeech.audioKind(original)!=null)return null;
        String text=LearningIntents.normalize(original).replaceAll("[\\s，,。！？?!；;“”‘’「」『』]","").replaceFirst("(?:呢|呀|啊|吧|嘛|吗|来着)$","");
        boolean writingInstruction=text.matches("写[\\u4e00-\\u9fff]{1,16}字?");
        if(writingInstruction)text=text.substring(1)+"怎么写";
        String correction="^(?:(?:不对|不是))?(?:我说的是|我是说|我说|我要查的是|我查的是|是)";
        boolean corrected=text.matches(correction+".+");
        if(corrected)text=text.replaceFirst(correction,"");
        if(text.matches("^(?:我(?:们)?|你(?:们)?|他(?:们)?|她(?:们)?)(?:家的?)?(?:孩子|宝宝)?的名字.*")
            ||text.matches("^(?:孩子|爸爸|妈妈)的名字.*"))return null;
        boolean explicit=text.matches(".*(?:怎么|笔顺|笔画|拼音|声母|韵母|声调).*");
        String polite=text.replaceFirst("^(?:请)?(?:帮我)?","");
        if(polite.matches("的名字(?:怎么.*|的?(?:笔顺|笔画|拼音))"))polite=polite.substring(1);
        boolean lookup=polite.matches("^(?:查一下|查查|查字|查词|查询|查).+");
        String value=polite.replaceFirst("^(?:查一下|查查|查字|查词|查询|查)(?:汉字)?","");
        if((explicit||awaiting||corrected||lookup)&&value.matches("日月[明名鸣](?:的[明名鸣])?(?:字)?(?:(?:怎么(?:读|写|拼(?:写|读)?)?)|(?:的?(?:笔顺|笔顺过程图|笔画过程图|笔画|拼音)))?"))return new Query("明",false,null);
        if(!explicit&&!awaiting&&!corrected&&!lookup)return null;
        if(lookup&&value.matches("[\\u4e00-\\u9fff]{2,6}的"))
            return new Query(null,false,"还没听完整，想查这个词里的哪一个字？请把那个字再说一遍，或直接说完整词语。");
        String ending="(?:怎么(?:读|写|拼(?:写|读)?)?|的?(?:笔顺|笔画|拼音|声母|韵母|声调))(?:的)?";
        var pair=Pattern.compile("^([\\u4e00-\\u9fff]{2,6})的([\\u4e00-\\u9fff])(?:字)?"+((awaiting||corrected||lookup)?"(?:"+ending+")?":ending)+"$").matcher(value);
        if(pair.matches()){
            Set<String> choices=new LinkedHashSet<>();
            for(char c:pair.group(1).toCharArray())if(sameSound(String.valueOf(c),pair.group(2)))choices.add(String.valueOf(c));
            if(choices.size()==1)return new Query(choices.iterator().next(),false,null);
            if(lookup)return new Query(null,false,"词语和后面的字还没对上。请再说一次想查哪个字，或直接查完整词语。");
        }
        if(!explicit)return null;
        if(value.matches("(?:这个字|这一个字)(?:怎么(?:读|写|拼)?|的?(?:笔顺|笔画|拼音))")){
            if(current!=null&&current.matches("[\\u4e00-\\u9fff]"))return new Query(current,true,null);
            return new Query(null,false,"想查哪一个汉字呢？可以用词语说明，例如日月明的明。");
        }
        var single=Pattern.compile("^([\\u4e00-\\u9fff])字"+ending+"$").matcher(value);
        if(!single.matches()){
            if(!writingInstruction&&!LearningIntents.normalize(original).startsWith("查")
                &&!value.matches(".*(?:笔顺|笔画|拼音|声母|韵母|声调|这个字|这个词|词语).*"))return null;
            var word=Pattern.compile("^([\\u3400-\\u9fff]{1,16}?)(?:(?:这个|这一个)?(?:字|词语|词))?"+ending+"$").matcher(value);
            if(!word.matches())return null;
            // Removing punctuation must not join a previous sentence to a
            // contextual request and make it a new dictionary target. Explicit
            // spelling clues above (查汉字，明天的明) have already been resolved.
            if(LearningIntents.normalize(original).matches("(?s).*[，,。！？?!；;].*"))
                return new Query(null,false,"刚才的查字请求还不清楚，请直接说想查的字或词语，再说要看笔顺还是听拼音。");
            return new Query(word.group(1),false,null);
        }
        String spoken=single.group(1);
        if(current!=null&&current.matches("[\\u4e00-\\u9fff]")&&sameSound(current,spoken))return new Query(current,!current.equals(spoken),null);
        if(spoken.equals("名"))return new Query(null,false,"你是想查日月明的明，还是姓名的名？可以用词语告诉我，暂时先不替你选。");
        return new Query(spoken,false,null);
    }
}
