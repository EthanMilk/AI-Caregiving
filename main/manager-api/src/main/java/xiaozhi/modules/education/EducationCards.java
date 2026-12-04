package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.springframework.core.io.ClassPathResource;

/** Versioned, small display cards, independent from the audio model and layout theme. */
final class EducationCards {
    private EducationCards() { }
    static Map<String,Object> word(Map<String,Object> entry,ObjectMapper json,int requested,String view){
        String q=entry.get("query").toString(),language=entry.get("language").toString();
        var card=new LinkedHashMap<String,Object>();
        card.put("id",EducationService.id());card.put("schemaVersion",2);card.put("query",q);card.put("language",language);
        card.put("title",q);card.put("text",entry.get("meaningZh"));card.put("pages",wordPages(Objects.toString(entry.get("meaningZh"),"")));
        card.put("meaningZh",entry.get("meaningZh"));card.put("capabilities",entry.get("capabilities"));
        if("en".equals(language)){
            card.put("word",q);card.put("englishMode",Set.of("overview","word","spell","phonics").contains(view)?view:"overview");
            card.put("phonics",entry.get("graphemes"));card.put("phonemes",entry.get("phonemes"));
            card.put("graphemePositions",entry.get("graphemePositions"));
            card.put("teachingNote",entry.get("teachingNote"));card.put("teachingType",entry.get("teachingType"));
            card.put("canPhonics",Boolean.TRUE.equals(entry.get("phonicsAvailable")));card.put("canSpell",Boolean.TRUE.equals(entry.get("spellAudioAvailable")));
            card.put("canWordAudio",Boolean.TRUE.equals(entry.get("wordAudioAvailable")));
            card.put("detail",Boolean.TRUE.equals(entry.get("phonicsAvailable"))?"听拼写 / 听拼读 / 听单词发音":"听拼写 / 听单词发音 · 暂无分组拼读");
            card.put("visualKind","english");
            List<String> groups=json.convertValue(entry.get("graphemes"),List.class);
            String text="拼写："+String.join("-",(List<String>)entry.get("letters"))+"\n拼读："+(groups.isEmpty()?"暂无已编排分组":String.join(" / ",groups))+"\n"+entry.get("meaningZh")+"\n"+entry.get("teachingNote");
            card.put("pages",wordPages(text));
            illustration(card,q);
        }else{
            var glyphs=(List<Map<String,Object>>)entry.get("characters");int index=Math.max(0,Math.min(requested,glyphs.size()-1));
            var glyph=glyphs.get(index);var readings=(List<?>)glyph.get("pinyin");String pinyin=readings.isEmpty()?"":readings.getFirst().toString();
            card.put("title",glyph.get("character")+(glyphs.size()>1?" · "+(index+1)+"/"+glyphs.size():""));
            card.put("character",glyph.get("character"));card.put("characterIndex",index);card.put("characterCount",glyphs.size());
            card.put("pinyin",pinyin);card.put("wordPinyin",entry.get("pinyin"));card.put("asciiPinyin",EducationCatalog.asciiPinyin(pinyin));
            card.put("pinyinDiagram",glyph.get("pinyinDiagram"));card.put("canPinyinAudio",glyph.get("pinyinAudioAvailable"));
            String example=Objects.toString(glyph.get("pinyinAudioExample"),"");
            if(!example.isBlank())card.put("pinyinAudioExample",example);
            card.put("canStroke",glyph.get("strokeAvailable"));card.put("medians",json.convertValue(glyph.get("medians"),List.class));
            card.put("chineseMode",view.equals("pinyin")?"pinyin":"overview");
            if(view.equals("steps"))card.put("strokeView","steps");
            card.put("detail",glyphs.size()>1?"第"+(index+1)+"/"+glyphs.size()+"字 · 下一个字 / 听拼音":"重播笔顺 / 看拼音图 / 听拼音");
            card.put("visualKind",view.equals("pinyin")&&glyph.get("pinyinDiagram") instanceof Map<?,?> d&&!d.isEmpty()?"pinyin":view.equals("pinyin")?"text":Boolean.TRUE.equals(glyph.get("strokeAvailable"))?"stroke":"text");
            if(!Boolean.TRUE.equals(glyph.get("strokeAvailable")))card.put("detail","暂无该字笔顺 · 可查看拼音和释义");
            illustration(card,Objects.toString(entry.get("illustrationKey"),""));
        }
        int strokes=card.get("medians") instanceof List<?> s?s.size():0;
        card.put("autoCloseMs",Math.min(120000,Math.max(30000,strokes*1100+((strokes+3)/4)*6500+15000)));
        return card;
    }
    private static List<String> wordPages(String value){
        var pages=new ArrayList<String>();String text=value;
        while(!text.isEmpty()&&pages.size()<8){int end=text.offsetByCodePoints(0,Math.min(56,text.codePointCount(0,text.length())));pages.add(text.substring(0,end));text=text.substring(end);}
        if(!text.isEmpty())pages.set(7,pages.get(7)+"…详见后台");
        return pages.isEmpty()?List.of(""):pages;
    }
    private static void illustration(Map<String,Object> card,String key){
        if(!key.matches("[a-z]{1,32}"))return;
        try(var input=new ClassPathResource("education/illustrations/"+key+".rgb565").getInputStream()){
            byte[] raw=input.readNBytes(6273);if(raw.length!=6272)return;
            int hash=0x811c9dc5;for(byte b:raw)hash=(hash^(b&255))*0x01000193;
            card.put("illustrationKey",key);card.put("illustrationData",Base64.getEncoder().encodeToString(raw));
            card.put("illustrationHash",String.format("%08x",hash));
        }catch(java.io.IOException ignored){ /* Meaning text and real capability remain available. */ }
    }
}
