package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.zip.GZIPInputStream;
import org.springframework.beans.factory.annotation.*;
import org.springframework.stereotype.Component;

/** Licensed local Chinese definitions, independent of pronunciation and stroke metadata. */
@Component
public class ChineseDefinitions {
    private final ObjectMapper json;private final Path root;private final JsonNode manifest;
    private final Map<Integer,JsonNode> loaded=new LinkedHashMap<>(8,.75f,true);private final Map<Integer,Integer> sizes=new HashMap<>();private long bytes;
    private final Map<Integer,Set<String>> indexes=new LinkedHashMap<>(8,.75f,true);
    @Autowired public ChineseDefinitions(ObjectMapper json,@Value("${education.dictionary.directory:data/dictionaries}")String path){this(json,Path.of(path));}
    ChineseDefinitions(ObjectMapper json,Path path){this.json=json;root=path.toAbsolutePath().normalize().resolve("chinese-definitions");JsonNode m=json.createObjectNode();try{Path f=root.resolve("manifest.json");if(Files.isRegularFile(f)&&Files.size(f)<100000)m=json.readTree(Files.readAllBytes(f));}catch(IOException ignored){}manifest=m;}
    private synchronized JsonNode shard(int n){
        JsonNode present=loaded.get(n);if(present!=null)return present;
        try{String name=String.format(Locale.ROOT,"definitions-%02d.json.gz",n);Path file=root.resolve(name);if(Files.isSymbolicLink(file)||Files.size(file)>4_000_000)return json.createObjectNode();byte[] raw=Files.readAllBytes(file);
            if(!HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(raw)).equals(manifest.path("files").path(name).path("sha256").asText()))return json.createObjectNode();
            try(var in=new GZIPInputStream(new ByteArrayInputStream(raw))){raw=in.readNBytes(8_000_001);}if(raw.length>8_000_000)return json.createObjectNode();JsonNode value=json.readTree(raw);if(!value.isObject())return json.createObjectNode();
            loaded.put(n,value);sizes.put(n,raw.length);bytes+=raw.length;while(loaded.size()>1&&(loaded.size()>4||bytes>12L*1024*1024)){Integer first=loaded.keySet().iterator().next();loaded.remove(first);bytes-=sizes.remove(first);}return value;
        }catch(Exception ignored){return json.createObjectNode();}
    }
    public JsonNode lookup(String q){
        if(q==null||q.isBlank()||q.codePointCount(0,q.length())>16||!q.codePoints().allMatch(c->Character.UnicodeScript.of(c)==Character.UnicodeScript.HAN))return null;
        JsonNode record=shard(q.codePointAt(0)%64).path(q);String text=record.path("text").asText();if(text.isBlank())return null;
        List<Object> examples=new ArrayList<>();if(!record.path("example").asText().isBlank())examples.add(Map.of("text",record.path("example").asText(),"translation",""));
        var data=json.createObjectNode();data.putArray("definitions").add(json.valueToTree(Map.of("text",text,"language","zh","partOfSpeech","","reading","","examples",examples,"source","chinese-xinhua 开源整理")));
        data.set("sources",json.valueToTree(List.of(Map.of("name","chinese-xinhua 开源整理","url",manifest.path("url").asText("https://github.com/pwxcoo/chinese-xinhua"),"license",manifest.path("license").asText("MIT"),"version",manifest.path("version").asText()))));
        data.put("key","zh:"+q);data.put("retrievedAt",java.time.Instant.now().toString());data.put("sourceHeadword",q);data.put("incomplete",record.path("excerpt").asBoolean());data.put("localDefinition",true);return data;
    }
    public synchronized boolean known(String q){if(q==null||q.isBlank())return false;int n=q.codePointAt(0)%64;Set<String> index=indexes.get(n);if(index==null)try{
        String name=String.format(Locale.ROOT,"index-%02d.json.gz",n);Path file=root.resolve(name);if(Files.isSymbolicLink(file)||Files.size(file)>200_000)return false;byte[] raw=Files.readAllBytes(file);
        if(!HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(raw)).equals(manifest.path("indexes").path(name).path("sha256").asText()))return false;
        try(var in=new GZIPInputStream(new ByteArrayInputStream(raw))){raw=in.readNBytes(400_001);}if(raw.length>400_000)return false;var values=new HashSet<String>();for(JsonNode word:json.readTree(raw))values.add(word.asText());index=Set.copyOf(values);indexes.put(n,index);while(indexes.size()>8)indexes.remove(indexes.keySet().iterator().next());
    }catch(Exception e){return false;}return index.contains(q);}
    public Map<String,Object> info(){return Map.of("version",manifest.path("version").asText(),"characters",manifest.at("/counts/characters").asInt(),"words",manifest.at("/counts/words").asInt());}
}
