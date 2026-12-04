package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import javax.sound.sampled.*;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** Shared, bounded English demonstrations. The Chinese companion voice is independent. */
@Component
public class EducationAudio {
    private static final class DemoBusy extends IOException {
        private static final long serialVersionUID=1L;
        DemoBusy(){super("EDUCATION_AUDIO_BUSY");}
    }
    public record Recording(String locale, String artist, String url, String license, String licenseUrl,
                            String sourceSha1) {
        public String label() {
            return "en-GB".equals(locale) ? "英式真人录音" : "美式真人录音";
        }
    }

    private final Map<String, Recording> recordings;
    private final String executable;
    private final Semaphore workers=new Semaphore(2);
    private final Map<String,byte[]> generated=new LinkedHashMap<>(64,.75f,true);
    private final Map<String,Object> manifest;

    public EducationAudio(){this(System.getenv("EDUCATION_ESPEAK"));}
    EducationAudio(String command){
        executable=resolveExecutable(command);
        try(var input=new ClassPathResource("education/commons-english/recordings.json").getInputStream()) {
            recordings=new ObjectMapper().readValue(input,
                new com.fasterxml.jackson.core.type.TypeReference<Map<String,Recording>>() {});
        } catch(IOException failure) {
            throw new UncheckedIOException("Could not load English recording credits",failure);
        }
        Map<String,Object> loaded=Map.of();
        try(var input=new ClassPathResource("education/audio/manifest.json").getInputStream()){
            loaded=new ObjectMapper().readValue(input,Map.class);
        }catch(IOException ignored){ /* Audio remains usable without animation metadata. */ }
        manifest=loaded;
    }
    private static String resolveExecutable(String command){
        if(command!=null&&!command.isBlank()){
            try{var path=Path.of(command);return path.isAbsolute()&&Files.isRegularFile(path)?path.toString():null;}
            catch(InvalidPathException ignored){return null;}
        }
        for(String parent:Objects.toString(System.getenv("PATH"),"").split(File.pathSeparator)){
            if(parent.isBlank())continue;
            try{var path=Path.of(parent).resolve(System.getProperty("os.name").startsWith("Windows")?"espeak-ng.exe":"espeak-ng");
                if(Files.isRegularFile(path))return path.toAbsolutePath().toString();
            }catch(InvalidPathException ignored){ /* Ignore an unrelated malformed PATH entry. */ }
        }
        return null;
    }
    public Recording recording(String word) {
        return recordings.get(word);
    }

    public boolean dynamicAvailable(){return executable!=null;}
    public Map<String,Object> describeVariant(String word,String id)throws Exception{
        if(!word.matches("[a-z]{1,32}")||!id.matches("[a-z]{1,24}"))throw new RenException("读音标识无效");
        var resource=new ClassPathResource("education/audio/sense-"+word+"-"+id+".wav");
        if(!resource.exists())return Map.of("available",false,"status","UNAVAILABLE","reason","这一读音的示范音尚未准备");
        byte[] raw;
        try(var input=resource.getInputStream()){raw=input.readNBytes(2097153);validate(raw);}
        int ms=duration(raw);
        return Map.of("available",true,"status","READY","mime","audio/wav","data",Base64.getEncoder().encodeToString(raw),
            "cue",Map.of("word",word,"kind","word","variant",id,"locale","en-GB","durationMs",ms,
                "steps",List.of(Map.of("phase","blend","index",0,"startMs",0,"endMs",ms))));
    }

    public Map<String,Object> describe(String kind,String word)throws Exception{
        return describe(kind,word,true);
    }
    public Map<String,Object> describe(String kind,String word,boolean known)throws Exception{
        word="word".equals(kind)?EducationWords.lookupKey(word):EducationWords.normalize(word);
        validateKey(kind,word);
        if("phonics".equals(kind)&&!new ClassPathResource("education/audio/phonics-"+word+".wav").exists())
            return Map.of("available",false,"status","UNAVAILABLE","word",word,"kind",kind,"reason","这个词尚未编排分组拼读，可以听整词发音和字母拼写。");
        if("word".equals(kind)&&recording(word)==null&&!new ClassPathResource("education/audio/word-"+word+".wav").exists()
            &&!EducationWords.timeAbbreviation(word)
            &&!(word.length()==1&&new ClassPathResource("education/audio/letter-"+word+".wav").exists())
            &&(!known||!dynamicAvailable()))
            return Map.of("available",false,"status","UNAVAILABLE","word",word,"kind",kind,"reason","当前没有确认可用的整词示范音，可以先听字母拼写。");
        byte[] raw;
        try{raw=read(kind,word);}
        catch(IOException|UnsupportedAudioFileException failure){
            return Map.of("available",false,"status",failure instanceof DemoBusy?"BUSY":"RETRYABLE_ERROR",
                "word",word,"kind",kind,"reason","这次示范音没有生成成功，请稍后重试。可以先查看图示。");
        }
        var cue=new LinkedHashMap<String,Object>();
        cue.put("word",word);cue.put("kind",kind);cue.put("locale","en-GB");cue.put("durationMs",duration(raw));
        String key=("word".equals(kind)&&word.length()==1?"letter":kind)+"-"+word;
        var recording="word".equals(kind)?recording(word):null;
        if(recording!=null){
            cue.put("locale",recording.locale());cue.put("recording",recording);
            cue.put("steps",List.of(Map.of("phase","blend","index",0,"startMs",0,"endMs",duration(raw))));
        }
        else if(manifest.get("files") instanceof Map<?,?> files&&files.get(key) instanceof Map<?,?> file&&file.get("steps") instanceof List<?> steps)
            cue.put("steps",steps);
        else if("spell".equals(kind)){
            var steps=spellingSteps(word);
            if(known)try{
                byte[] whole=read("word",word);int start=duration(raw);raw=join(raw,whole);
                if(duration(raw)>start)steps.add(Map.of("phase","blend","index",0,"startMs",start,"endMs",duration(raw)));
            }catch(Exception ignored){ /* Keep the correctly available spelling, no guessed word. */ }
            cue.put("steps",steps);cue.put("durationMs",duration(raw));
        }
        else cue.put("steps",List.of(Map.of("phase","blend","index",0,"startMs",0,"endMs",duration(raw))));
        return Map.of("available",true,"status","READY","mime","audio/wav","data",Base64.getEncoder().encodeToString(raw),"cue",cue);
    }
    public byte[] read(String kind,String word)throws Exception{
        if("word".equals(kind))word=EducationWords.lookupKey(word);
        validateKey(kind,word);
        if("word".equals(kind)&&recording(word)!=null){
            var recording=new ClassPathResource("education/commons-english/"+word+".wav");
            try(var input=recording.getInputStream()){byte[] raw=input.readNBytes(2097153);validate(raw);return raw;}
        }
        if("word".equals(kind)&&EducationWords.timeAbbreviation(word))
            return join(read("letter",word.substring(0,1)),read("letter","m"));
        if("word".equals(kind)&&word.matches("[a-z]"))kind="letter";
        var resource=new ClassPathResource("education/audio/"+kind+"-"+word+".wav");
        if(resource.exists())try(var input=resource.getInputStream()){byte[] raw=input.readNBytes(2097153);validate(raw);return raw;}
        if("word".equals(kind))return synthesize(word);
        if(!"spell".equals(kind))throw new RenException("这个示范音还未编排");
        var pcm=new ByteArrayOutputStream();AudioFormat format=null;
        for(char letter:word.toCharArray()){
            try(var input=new ClassPathResource("education/audio/letter-"+EducationWords.audioToken(letter)+".wav").getInputStream();var audio=AudioSystem.getAudioInputStream(new BufferedInputStream(input))){
                if(format==null)format=audio.getFormat();
                if(!format.matches(audio.getFormat())||format.getSampleSizeInBits()!=16||format.isBigEndian()||!AudioFormat.Encoding.PCM_SIGNED.equals(format.getEncoding()))throw new IOException("EDUCATION_AUDIO_FORMAT");
                byte[] clip=audio.readNBytes(65537);if(clip.length>65536)throw new IOException("EDUCATION_AUDIO_TOO_LARGE");pcm.write(clip);
                pcm.write(new byte[(int)(format.getSampleRate()*.08)*format.getFrameSize()]);
            }
            if(pcm.size()>1800000)throw new IOException("EDUCATION_AUDIO_TOO_LARGE");
        }
        var output=new ByteArrayOutputStream();
        try(var audio=new AudioInputStream(new ByteArrayInputStream(pcm.toByteArray()),format,pcm.size()/format.getFrameSize())){AudioSystem.write(audio,AudioFileFormat.Type.WAVE,output);}
        return output.toByteArray();
    }
    private static void validateKey(String kind,String word){
        boolean valid=Set.of("word","spell","phonics","letter").contains(kind)
            &&("word".equals(kind)?EducationWords.lookupValid(word):EducationWords.valid(word));
        if(!valid)throw new RenException("示范音标识无效");
    }

    private byte[] synthesize(String word)throws Exception{
        if(executable==null)throw new RenException("英语示范服务尚未配置");
        synchronized(generated){byte[] cached=generated.get(word);if(cached!=null)return cached.clone();}
        if(!workers.tryAcquire())throw new DemoBusy();
        Path temporary=null;Process process=null;
        try{
            synchronized(generated){byte[] cached=generated.get(word);if(cached!=null)return cached.clone();}
            temporary=Files.createTempFile("xiaozhi-english-",".wav");
            // No shell: words and paths are separate process arguments.
            var command=new ArrayList<String>();command.add(executable);
            var data=Path.of(executable).getParent();
            // Portable Windows builds need an explicit data root. A packaged
            // Linux installation keeps its normal system data discovery.
            if(data!=null&&Files.isDirectory(data.resolve("espeak-ng-data")))command.add("--path="+data);
            command.addAll(List.of("-v","en-gb","-s","125","-b","1","-w",temporary.toString(),"--stdin"));
            process=new ProcessBuilder(command)
                .redirectOutput(ProcessBuilder.Redirect.DISCARD).redirectError(ProcessBuilder.Redirect.DISCARD).start();
            try(var input=process.getOutputStream()){input.write(word.getBytes(java.nio.charset.StandardCharsets.UTF_8));}
            if(!process.waitFor(4,TimeUnit.SECONDS)||process.exitValue()!=0)throw new IOException("ENGLISH_SYNTHESIS_FAILED");
            if(Files.size(temporary)>1048576)throw new IOException("EDUCATION_AUDIO_TOO_LARGE");
            byte[] raw=Files.readAllBytes(temporary);validate(raw);
            synchronized(generated){
                generated.put(word,raw);
                while(generated.size()>64||generated.values().stream().mapToLong(value->value.length).sum()>16*1024*1024)
                    generated.remove(generated.keySet().iterator().next());
            }
            return raw.clone();
        }finally{
            try{
                if(process!=null&&process.isAlive()){process.destroyForcibly();process.waitFor(1,TimeUnit.SECONDS);}
                if(temporary!=null)Files.deleteIfExists(temporary);
            }finally{workers.release();}
        }
    }
    private List<Map<String,Object>> spellingSteps(String word)throws Exception{
        var steps=new ArrayList<Map<String,Object>>();int index=0;double position=0;
        for(char letter:word.toCharArray()){
            int start=(int)Math.round(position);
            try(var sound=AudioSystem.getAudioInputStream(new ByteArrayInputStream(read("letter",EducationWords.audioToken(letter))))){
                double rate=sound.getFormat().getFrameRate();
                position+=sound.getFrameLength()*1000.0/rate+(int)(rate*.08)*1000.0/rate;
            }
            steps.add(Map.of("phase","spell","index",index++,"startMs",start,"endMs",(int)Math.round(position)));
        }
        return steps;
    }
    private static byte[] join(byte[] first,byte[] second)throws Exception{
        try(var a=AudioSystem.getAudioInputStream(new ByteArrayInputStream(first));var b=AudioSystem.getAudioInputStream(new ByteArrayInputStream(second))){
            if(!a.getFormat().matches(b.getFormat()))return first;
            var pcm=new ByteArrayOutputStream();a.transferTo(pcm);b.transferTo(pcm);
            var format=a.getFormat();var out=new ByteArrayOutputStream();
            try(var joined=new AudioInputStream(new ByteArrayInputStream(pcm.toByteArray()),format,pcm.size()/format.getFrameSize())){
                AudioSystem.write(joined,AudioFileFormat.Type.WAVE,out);
            }
            byte[] raw=out.toByteArray();validate(raw);return raw;
        }
    }
    private static int duration(byte[] raw)throws Exception{
        try(var audio=AudioSystem.getAudioInputStream(new ByteArrayInputStream(raw))){return Math.round(audio.getFrameLength()*1000/audio.getFormat().getFrameRate());}
    }
    private static void validate(byte[] raw)throws Exception{
        if(raw.length>2097152||raw.length<44)throw new IOException("EDUCATION_AUDIO_SIZE");
        try(var audio=AudioSystem.getAudioInputStream(new ByteArrayInputStream(raw))){
            var f=audio.getFormat();
            if(f.getChannels()!=1||f.getSampleSizeInBits()!=16||f.isBigEndian()||!AudioFormat.Encoding.PCM_SIGNED.equals(f.getEncoding())
                ||f.getSampleRate()<16000||f.getSampleRate()>48000||audio.getFrameLength()<1600)throw new IOException("EDUCATION_AUDIO_FORMAT");
        }
    }
}
