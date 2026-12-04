package xiaozhi.modules.education;

import java.io.*;
import java.util.*;
import javax.sound.sampled.*;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** Attributed syllable recordings. Never substitutes first tone for neutral tone. */
@Component
public class EducationPinyinAudio {
    private static final Map<String,String> CONTEXT=Map.of("le5","算了","men5","我们","de5","是的","zi5","孩子","me5","什么");
    public static boolean valid(String key){return key!=null&&key.matches("[a-zv]{1,12}[1-5]");}
    private static ClassPathResource resource(String key){
        var exact=new ClassPathResource("education/pinyin/"+key+".wav");
        if(exact.exists())return exact;
        if(key.matches("[jqx]u(?:e|an|n)?[1-5]")){
            var alias=new ClassPathResource("education/pinyin/"+key.charAt(0)+"v"+key.substring(2)+".wav");
            if(alias.exists())return alias;
        }
        return CONTEXT.containsKey(key)?new ClassPathResource("education/pinyin-context/"+key+".wav"):exact;
    }
    public static boolean available(String key){return valid(key)&&resource(key).exists();}
    public static String example(String key){
        return valid(key)&&resource(key).getPath().startsWith("education/pinyin-context/")&&available(key)?CONTEXT.get(key):"";
    }
    public Map<String,Object> describe(String key)throws Exception{
        if(!valid(key))throw new RenException("拼音示范音标识无效");
        if(!available(key))return Map.of("available",false,"status","UNAVAILABLE","kind","pinyin","word",key,"reason","当前没有这一读音的独立录音，可听台湾音色的字词讲解。不会用其他声调代替。");
        byte[] raw;
        try(var input=resource(key).getInputStream()){raw=input.readNBytes(262145);}
        if(raw.length>262144)throw new IOException("PINYIN_AUDIO_SIZE");
        int duration;
        try(var clip=AudioSystem.getAudioInputStream(new ByteArrayInputStream(raw))){
            var format=clip.getFormat();
            if(format.getChannels()!=1||format.getSampleSizeInBits()!=16||format.isBigEndian()||format.getSampleRate()!=16000)throw new IOException("PINYIN_AUDIO_FORMAT");
            duration=Math.round(clip.getFrameLength()*1000/format.getFrameRate());
        }
        var cue=Map.of("word",key,"kind","pinyin","language","zh","locale","zh-CN","durationMs",duration,
            "steps",List.of(Map.of("phase","blend","index",0,"startMs",0,"endMs",duration)));
        String example=example(key);
        return Map.of("available",true,"status","READY","mime","audio/wav","data",Base64.getEncoder().encodeToString(raw),"cue",cue,
            "example",example,"source",(example.isEmpty()?"Chen Wang":"Yue Tan")+" / Hugo Lopez, audio-cmn; CC BY-SA; see bundled attribution");
    }
}
