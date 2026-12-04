package xiaozhi.modules.education;

import java.text.Normalizer;
import java.util.*;

/** Display decomposition only. It never chooses a pronunciation from spelling. */
public final class EducationPinyin {
    private EducationPinyin() { }
    private static final Set<String> WHOLE=Set.of("zhi","chi","shi","ri","zi","ci","si","yi","wu","yu","ye","yue","yuan","yin","yun","ying");
    private static final List<String> INITIALS=List.of("zh","ch","sh","b","p","m","f","d","t","n","l","g","k","h","j","q","x","r","z","c","s","y","w");
    public static Map<String,Object> describe(String value) {
        String syllable=value==null?"":value.strip().toLowerCase(Locale.ROOT);
        if(syllable.isEmpty() || syllable.length()>24 || syllable.contains(" "))return Map.of();
        int tone=5;
        String[] marks={"āēīōūǖ","áéíóúǘ","ǎěǐǒǔǚ","àèìòùǜ"};
        for(int index=0;index<marks.length;index++)
            for(char letter:syllable.toCharArray())if(marks[index].indexOf(letter)>=0)tone=index+1;
        String base=syllable.replaceAll("[ǖǘǚǜü]","v");
        base=Normalizer.normalize(base,Normalizer.Form.NFD).replaceAll("\\p{M}","").replace('v','ü');
        if(!base.matches("[a-zü]+"))return Map.of();
        String kind=WHOLE.contains(base)?"whole":base.equals("r")?"erhua":"split";
        String initial="";
        if(kind.equals("split"))for(String candidate:INITIALS)if(base.startsWith(candidate)){initial=candidate;break;}
        String ending=base.substring(initial.length());
        String note="";
        if(Set.of("j","q","x").contains(initial)&&ending.startsWith("u")){
            ending="ü"+ending.substring(1);
            note="ü 与 j、q、x 相拼时省写两点；这里仍按 ü 学习，不按 u 学习。";
        }else if(kind.equals("whole")&&base.startsWith("yu")){
            note="整体认读音节直接读；这里的 u 是 ü 省写两点后的写法。";
        }
        List<String> parts=kind.equals("split")?(initial.isEmpty()?List.of(ending):List.of(initial,ending)):List.of(base);
        Map<String,Object> result=new LinkedHashMap<>();
        result.put("syllable",syllable);result.put("base",base);result.put("initial",initial);result.put("final",ending);
        result.put("tone",tone);result.put("kind",kind);result.put("parts",parts);result.put("toneLabel",kind.equals("erhua")?"儿化尾":tone==5?"轻声":"第"+tone+"声");
        result.put("key",base.replace('ü','v')+tone);
        result.put("note",note);
        return result;
    }
    public static List<String> syllables(String value) {
        if(value==null||value.isBlank())return List.of();
        return Arrays.stream(value.strip().split("\\s+")).filter(s -> !s.isBlank()).toList();
    }
}
