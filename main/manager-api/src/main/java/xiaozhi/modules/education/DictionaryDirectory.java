package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.text.Normalizer;
import java.util.*;
import java.util.zip.GZIPInputStream;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** Versioned book directories; browsing metadata never starts definition downloads. */
@Component
public class DictionaryDirectory {
    private final ObjectMapper json;
    private final DictionaryLibrary library;
    private final Path root;
    private final JsonNode manifest;
    private final Map<String,JsonNode> loaded=new LinkedHashMap<>(8,.75f,true);
    public static final Set<String> BOOKS=Set.of("hanzi","words","english");
    private static final List<String> INITIALS=List.of("A","B","C","D","E","F","G","H","I","J","K","L","M","N","O","P","Q","R","S","T","U","V","W","X","Y","Z","OTHER");
    @Autowired
    public DictionaryDirectory(ObjectMapper json,DictionaryLibrary library,@Value("${education.dictionary.directory:data/dictionaries}")String directory){this(json,library,Path.of(directory));}
    DictionaryDirectory(ObjectMapper json,DictionaryLibrary library,Path directory){
        this.json=json;this.library=library;this.root=directory.toAbsolutePath().normalize().resolve("catalog-zh");JsonNode source=json.createObjectNode();
        try{Path file=root.resolve("manifest.json");if(Files.isRegularFile(file)&&Files.size(file)<4_000_000)source=json.readTree(Files.readAllBytes(file));}catch(IOException ignored){}
        this.manifest=source;
    }
    public String revision(String book){check(book);return book.equals("english")?library.info().get("englishVersion").toString():manifest.path("version").asText();}
    private void check(String book){if(!BOOKS.contains(book))throw new RenException("词典不存在");}
    private synchronized JsonNode data(String name){
        JsonNode value=loaded.get(name);if(value!=null)return value;
        if(!name.matches("(?:hanzi|words-(?:[A-Z]|OTHER))\\.json\\.gz"))throw new RenException("目录无效");
        try{
            Path file=root.resolve(name);if(Files.isSymbolicLink(file)||Files.size(file)>4_000_000)throw new IOException();
            byte[] bytes=Files.readAllBytes(file);String hash=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
            if(!hash.equals(manifest.path("files").path(name).path("sha256").asText()))throw new IOException();
            try(var input=new GZIPInputStream(new ByteArrayInputStream(bytes))){bytes=input.readNBytes(12_000_001);}
            if(bytes.length>12_000_000)throw new IOException();value=json.readTree(bytes);if(!value.isArray())throw new IOException();
            loaded.put(name,value);while(loaded.size()>4)loaded.remove(loaded.keySet().iterator().next());return value;
        }catch(Exception e){throw new RenException("词典目录暂未就绪，请稍后刷新");}
    }
    public List<Map<String,Object>> books(){
        List<Map<String,Object>> result=new ArrayList<>();
        for(String id:List.of("hanzi","words","english")){
            boolean english=id.equals("english");long count=english?((Number)library.info().get("englishEntries")).longValue():manifest.path(id.equals("hanzi")?"hanziCount":"wordCount").asLong();
            var book=new LinkedHashMap<String,Object>();book.put("id",id);book.put("title",title(id));book.put("glyph",id.equals("hanzi")?"字":id.equals("words")?"词":"Aa");
            book.put("description",id.equals("hanzi")?"拼音、部首、字义与笔顺":id.equals("words")?"词语、成语、用法与例句":"英英释义、英文发音与拼写拼读");
            book.put("total",count);book.put("ready",count>0);book.put("revision",revision(id));book.put("offline",english?count:library.savedCount(id));
            book.put("source",english?(library.extendedEnglishIndex()?"Open English Wordnet / ECDICT":"Open English Wordnet"):id.equals("hanzi")?"CC-CEDICT / Make Me a Hanzi / Unihan 字头目录":"CC-CEDICT / 项目补充词条目录");
            book.put("coverage",english?"英英释义来自 Open English Wordnet。收录真人录音的词条会标明口音和出处。":manifest.path("coverage").asText("目录正在准备"));
            book.put("sources",english?englishSources():manifest.path("sources"));
            book.put("initials",english?INITIALS.subList(0,26):INITIALS);result.add(book);
        }return result;
    }
    private List<Map<String,String>> englishSources(){
        var sources=new ArrayList<Map<String,String>>();
        sources.add(Map.of("name",OpenEnglishWordnet.NAME,"url",OpenEnglishWordnet.URL,"license",OpenEnglishWordnet.LICENSE));
        if(library.extendedEnglishIndex())sources.add(Map.of("name","ECDICT","url","https://github.com/skywind3000/ECDICT","license","MIT"));
        return sources;
    }
    public static String title(String id){return switch(id){case "hanzi"->"汉字字典";case "words"->"汉语词典";case "english"->"英语词典";default->"词典";};}
    private static String key(String value){
        String text=EducationCatalog.toneMarks(value.toLowerCase(Locale.ROOT).replace("v","ü"));
        return Normalizer.normalize(text,Normalizer.Form.NFD).replace("u\u0308","v").replaceAll("[\\p{M}\\s]","");
    }
    private List<String> groups(String book,String initial,String query){
        if(!initial.isBlank())return List.of(initial);
        if(book.equals("english")){if(!query.isBlank())return List.of(query.substring(0,1).toUpperCase(Locale.ROOT));return INITIALS.subList(0,26);}
        if(!query.isBlank()){
            if(Character.UnicodeScript.of(query.codePointAt(0))==Character.UnicodeScript.HAN){List<String> values=new ArrayList<>();for(JsonNode value:manifest.path("firstGroups").path(query.substring(0,query.offsetByCodePoints(0,1))))values.add(value.asText());return values;}
            // A polyphonic word may be indexed under a different first reading.
            String p=key(query);if(!p.isBlank()&&p.charAt(0)>='a'&&p.charAt(0)<='z')return INITIALS;
        }return INITIALS;
    }
    private Map<String,Object> item(JsonNode row,String book){
        String word=row.isTextual()?row.asText():row.path("word").asText();var item=new LinkedHashMap<String,Object>();
        item.put("word",word);item.put("pinyin",row.isTextual()?"":EducationCatalog.toneMarks(row.path("pinyin").asText()));
        item.put("radical",row.path("radical").asText());item.put("strokes",row.path("strokes").asInt());
        item.put("offline",library.offlineState(word,book.equals("english")?"en":"zh"));return item;
    }
    private String toneKey(String value){return EducationCatalog.toneMarks(value.toLowerCase(Locale.ROOT).replace("v","ü")).replaceAll("\\s","");}
    private boolean matchesPinyin(JsonNode row,String search,String query){
        if(query.matches("(?s).*[1-5āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ].*")){
            String tone=toneKey(query);if(toneKey(row.path("pinyin").asText()).startsWith(tone))return true;
            for(JsonNode value:row.path("readings"))if(toneKey(value.asText()).startsWith(tone))return true;return false;
        }
        if(row.path("search").asText().startsWith(search))return true;for(JsonNode value:row.path("searches"))if(value.asText().startsWith(search))return true;return false;
    }
    public Map<String,Object> browse(String book,String query,String initial,String radical,int strokes,int page,int pageSize){
        check(book);String q=query==null?"":query.strip(),letter=initial==null?"":initial.strip().toUpperCase(Locale.ROOT),r=radical==null?"":radical.strip();
        if(q.length()>64||(!letter.isEmpty()&&!INITIALS.contains(letter))||r.codePointCount(0,r.length())>1||strokes<0||strokes>64||(!book.equals("hanzi")&&(!r.isEmpty()||strokes!=0)))throw new RenException("请核对目录筛选条件");
        boolean english=book.equals("english");
        if(english&&!q.isEmpty()&&!EducationWords.lookupValid(q))throw new RenException("请输入英文单词或开头字母");
        q=english?EducationWords.lookupKey(q):q;int size=pageSize==50?50:20,number=Math.max(1,Math.min(page,50000));long skip=(number-1L)*size,total=0;
        List<JsonNode> selected=new ArrayList<>();String search=key(q);List<String> categories=groups(book,letter,q);
        List<String> supplemental=english&&!q.isBlank()?library.englishSupplementMatches(q).stream()
            .filter(word->letter.isEmpty()||word.startsWith(letter.toLowerCase(Locale.ROOT))).sorted().toList():List.of();
        for(String word:supplemental){
            if(total>=skip&&selected.size()<size)selected.add(json.getNodeFactory().textNode(word));
            total++;
        }
        
        if(book.equals("hanzi")){
            for(JsonNode row:data("hanzi.json.gz")){
                if(!letter.isEmpty()&&!letter.equals(row.path("initial").asText()))continue;
                if(!r.isEmpty()&&!r.equals(row.path("radical").asText()))continue;if(strokes>0&&strokes!=row.path("strokes").asInt())continue;
                if(!q.isEmpty()&&!row.path("word").asText().startsWith(q)&&!matchesPinyin(row,search,q))continue;
                if(total>=skip&&selected.size()<size)selected.add(row);total++;
            }
        }else for(String category:categories){
            if(!INITIALS.contains(category)||book.equals("english")&&category.equals("OTHER"))continue;
            if(q.isBlank()){
                long count=book.equals("english")?library.directorySize(category):manifest.path("files").path("words-"+category+".json.gz").path("count").asLong();long offset=Math.max(0,skip-total);
                if(offset<count&&selected.size()<size){JsonNode rows=book.equals("english")?library.directoryIndex(category):data("words-"+category+".json.gz");for(long at=offset;at<count&&selected.size()<size;at++)selected.add(rows.get((int)at));}total+=count;
            }else for(JsonNode row:book.equals("english")?library.directoryIndex(category):data("words-"+category+".json.gz")){String word=row.isTextual()?row.asText():row.path("word").asText();
                if(supplemental.contains(word)||!word.startsWith(q)&&!(book.equals("words")&&matchesPinyin(row,search,q)))continue;
                if(total>=skip&&selected.size()<size)selected.add(row);total++;
            }
        }
        var output=new LinkedHashMap<String,Object>();output.put("book",book);output.put("revision",revision(book));output.put("total",total);output.put("page",number);output.put("pageSize",size);
        output.put("items",selected.stream().map(row->item(row,book)).toList());output.put("hasMore",total>skip+selected.size());return output;
    }
    public List<String> batch(String book,String query,String initial,String radical,int strokes,int page,int pageSize,int count){
        if(!Set.of(20,50,100).contains(count))throw new RenException("请选择本页、50条或100条");
        List<String> result=new ArrayList<>();int size=pageSize==50?50:20,needed=count==20?size:count;
        for(int at=Math.max(1,Math.min(50000,page)),iterations=0;result.size()<needed&&iterations<6;at++,iterations++){
            var data=browse(book,query,initial,radical,strokes,at,size);
            for(var row:(List<Map<String,Object>>)data.get("items")){if(result.size()==needed)break;result.add(row.get("word").toString());}
            if(!Boolean.TRUE.equals(data.get("hasMore")))break;
        }return List.copyOf(result);
    }
    public List<String> radicals(){if(manifest.path("hanziCount").asLong()==0)return List.of();TreeSet<String> set=new TreeSet<>();for(JsonNode row:data("hanzi.json.gz"))if(!row.path("radical").asText().isBlank())set.add(row.path("radical").asText());return List.copyOf(set);}
}
