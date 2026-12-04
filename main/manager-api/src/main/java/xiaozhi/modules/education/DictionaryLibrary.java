package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.*;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.zip.GZIPInputStream;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

/** Shared, source-attributed dictionary data. Online fetches never run on ASR candidates. */
@Component
public class DictionaryLibrary {
    private static final int BODY_LIMIT=1024*1024, DISK_LIMIT=64*1024*1024, CACHE_FILES=2048;
    private final ObjectMapper json;
    private final JsonNode supplements;
    private final OpenEnglishWordnet wordnet;
    private final JsonNode schoolGlosses;
    private final Path directory,cache,offline;
    private final Map<String,Boolean> saved=new HashMap<>();
    private long offlineBytes;
    private final long offlineLimit;
    private static final int OFFLINE_FILES=8192;
    private final boolean online;
    private final HttpClient http=HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2))
        .followRedirects(HttpClient.Redirect.NEVER).build();
    private final Map<String,JsonNode> packs=new LinkedHashMap<>(8,.75f,true);
    private final Map<String,Integer> indexCounts=new HashMap<>();
    private final Map<String,JsonNode> memory=new LinkedHashMap<>(128,.75f,true);
    private final Map<Integer,JsonNode> variants=new LinkedHashMap<>(8,.75f,true);
    private final Map<String,Miss> misses=new LinkedHashMap<>(128,.75f,true);
    private final ConcurrentMap<String,FutureTask<Lookup>> pending=new ConcurrentHashMap<>();
    private final Semaphore slots=new Semaphore(4);
    private JsonNode manifest;
    @Autowired(required=false) private ChineseDefinitions chineseDefinitions;
    public record Lookup(JsonNode data,String status,boolean stale) { }
    private record Miss(long until,String status) { }
    protected record Response(int status,byte[] body) { }

    @Autowired
    public DictionaryLibrary(ObjectMapper json,
        @Value("${education.dictionary.directory:data/dictionaries}") String directory,
        @Value("${education.dictionary.online:true}") boolean online) {
        this(json,Path.of(directory),online);
    }
    DictionaryLibrary(ObjectMapper json,Path directory,boolean online) {
        this(json,directory,online,64L*1024*1024);
    }
    DictionaryLibrary(ObjectMapper json,Path directory,boolean online,long offlineLimit) {
        this.json=json;this.wordnet=new OpenEnglishWordnet(json);this.directory=directory.toAbsolutePath().normalize();
        try(var input=new ClassPathResource("education/dictionary-supplement.json").getInputStream()){
            supplements=json.readTree(input);
        }catch(IOException e){throw new UncheckedIOException("Dictionary supplement could not be loaded",e);}
        try(var input=new ClassPathResource("education/school-zh-wiktionary.json.gz").getInputStream();
            var compressed=new GZIPInputStream(input)){
            schoolGlosses=json.readTree(compressed);
        }catch(IOException e){throw new UncheckedIOException("School dictionary definitions could not be loaded",e);}
        this.cache=this.directory.resolve("cache");this.online=online;
        this.offline=this.directory.resolve("offline/entries");this.offlineLimit=offlineLimit;
        try {
            Path file=this.directory.resolve("ecdict/manifest.json");
            if(Files.isRegularFile(file)) {
                JsonNode candidate=json.readTree(read(file,100_000));
                if(candidate.path("schemaVersion").asInt()==1&&candidate.path("shards").asInt()==128)manifest=candidate;
            }
        } catch(IOException ignored) { /* Missing or damaged packages remain an explicit unavailable state. */ }
        restoreOffline();
    }
    private void restoreOffline(){
        if(!Files.isDirectory(offline))return;
        try(var paths=Files.list(offline)){
            for(Path file:paths.filter(p->p.getFileName().toString().matches("[a-f0-9]{64}\\.json")).limit(OFFLINE_FILES+1).toList()){
                try{JsonNode value=json.readTree(read(file,256_000));String key=value.path("key").asText();
                    if(!key.matches("(?:zh|en):.+")||!digest(key.getBytes(StandardCharsets.UTF_8)).concat(".json").equals(file.getFileName().toString())||!validSaved(value,key))continue;
                    saved.put(key,!value.path("incomplete").asBoolean());offlineBytes+=Files.size(file);
                }catch(Exception ignored){}
            }
        }catch(IOException ignored){}
    }
    private boolean validSaved(JsonNode value,String key){
        if(!value.path("key").asText().equals(key)||!value.path("definitions").isArray()||value.path("definitions").isEmpty())return false;
        try{Instant.parse(value.path("retrievedAt").asText());return true;}catch(Exception e){return false;}
    }
    JsonNode directoryIndex(String category){
        if(!category.matches("[A-Z]"))return json.createArrayNode();
        JsonNode rows=manifest==null?wordnet.index(category):pack("index-"+category.toLowerCase(Locale.ROOT)+".json.gz");
        if(!rows.isArray())throw new xiaozhi.common.exception.RenException("英语目录暂未就绪，请检查基础词库");
        synchronized(indexCounts){indexCounts.put(category,rows.size());}return rows;
    }
    int directorySize(String category){if(manifest==null)return wordnet.count(category);synchronized(indexCounts){Integer value=indexCounts.get(category);if(value!=null)return value;}return directoryIndex(category).size();}
    boolean extendedEnglishIndex(){return manifest!=null;}
    private boolean installedEnglish(String word){
        if(!EducationWords.lookupValid(word)||!word.matches("[a-z].*"))return false;
        String q=EducationWords.normalize(word);JsonNode rows=directoryIndex(q.substring(0,1).toUpperCase(Locale.ROOT));
        int lo=0,hi=rows.size()-1;while(lo<=hi){int at=(lo+hi)>>>1;int order=rows.get(at).asText().compareTo(q);if(order==0)return true;if(order<0)lo=at+1;else hi=at-1;}return false;
    }
    public synchronized String offlineState(String word,String language){
        if(language.equals("en")&&(wordnet.contains(word)||installedEnglish(word)))return "FULL";
        if(language.equals("zh")&&chineseDefinitions!=null&&chineseDefinitions.known(word))return "FULL";
        if(supplements.path(language).has(word))return "FULL";
        if(language.equals("zh")&&schoolGlosses.path("entries").has(word))return "FULL";
        Boolean state=saved.get(language+":"+word);return state==null?"NONE":state?"FULL":"PARTIAL";
    }
    public synchronized long savedCount(String book){return saved.keySet().stream().filter(key->key.startsWith("zh:")&&(book.equals("hanzi")?key.codePointCount(3,key.length())==1:key.codePointCount(3,key.length())>1)).count();}
    public synchronized Map<String,Object> offlineInfo(){return Map.of("bytes",offlineBytes,"limitBytes",offlineLimit,"entries",saved.size(),"entryLimit",OFFLINE_FILES);}
    public record Retained(String state,String reason,long bytes){}
    /** Deliberate saves have their own non-evicting pool; ordinary cache cleanup cannot remove them. */
    public Retained retainOffline(String word,String language){
        if(Thread.currentThread().isInterrupted())return new Retained("FAILED","任务已暂停",0);
        String state=offlineState(word,language);if(state.equals("FULL"))return new Retained("ALREADY_AVAILABLE","已在本地，无需重复下载",0);
        Lookup found=lookup(word,language,10000);if(Thread.currentThread().isInterrupted())return new Retained("FAILED","任务已暂停",0);
        if(found.data()==null)return new Retained("FAILED",found.status().equals("NOT_FOUND")?"来源未提供此词条":"来源暂时无法连接，可稍后重试",0);
        return pin(language+":"+word,found.data());
    }
    private synchronized Retained pin(String key,JsonNode value){
        if(!validSaved(value,key))return new Retained("FAILED","词条资料不完整",0);
        try{
            byte[] bytes=json.writeValueAsBytes(value);if(bytes.length>256_000)return new Retained("FAILED","词条超过大小限制",0);
            Files.createDirectories(offline);Path target=offline.resolve(digest(key.getBytes(StandardCharsets.UTF_8))+".json");
            long prior=Files.isRegularFile(target)?Files.size(target):0;
            if(offlineBytes-prior+bytes.length>offlineLimit||!saved.containsKey(key)&&saved.size()>=OFFLINE_FILES)return new Retained("FAILED","离线空间额度已满，已保存内容仍会保留",0);
            if(Files.getFileStore(offline).getUsableSpace()<32L*1024*1024)return new Retained("FAILED","磁盘可用空间不足",0);
            Path temp=Files.createTempFile(offline,"entry-",".tmp");
            try{Files.write(temp,bytes);Files.move(temp,target,StandardCopyOption.REPLACE_EXISTING);}finally{Files.deleteIfExists(temp);}
            boolean full=!value.path("incomplete").asBoolean();saved.put(key,full);offlineBytes=offlineBytes-prior+bytes.length;
            return new Retained(full?"SAVED":"PARTIAL",full?"已离线保存":"部分来源未就绪，已保存可用释义，可稍后补充",bytes.length);
        }catch(IOException e){return new Retained("FAILED","离线写入未完成，请检查磁盘",0);}
    }
    private static byte[] read(Path file,int max)throws IOException {
        if(Files.isSymbolicLink(file)||Files.size(file)>max)throw new IOException("Dictionary resource limit");
        try(var in=Files.newInputStream(file)){byte[] b=in.readNBytes(max+1);if(b.length>max)throw new IOException("Dictionary resource limit");return b;}
    }
    private static String digest(byte[] bytes) {
        try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));}
        catch(Exception e){throw new IllegalStateException(e);}
    }
    private synchronized JsonNode pack(String name) {
        if(manifest==null)return json.createObjectNode();
        JsonNode present=packs.get(name);if(present!=null)return present;
        if(!name.matches("(?:entries-[0-9]{3}|index-[a-z])\\.json\\.gz"))return json.createObjectNode();
        try {
            byte[] compressed=read(directory.resolve("ecdict").resolve(name),4_000_000);
            if(!digest(compressed).equals(manifest.path("files").path(name).asText()))return json.createObjectNode();
            byte[] bytes;
            try(var in=new GZIPInputStream(new ByteArrayInputStream(compressed))){bytes=in.readNBytes(8_000_001);}
            if(bytes.length>8_000_000)return json.createObjectNode();
            JsonNode value=json.readTree(bytes);packs.put(name,value);
            while(packs.size()>6)packs.remove(packs.keySet().iterator().next());return value;
        }catch(IOException ignored){return json.createObjectNode();}
    }
    private static int bucket(String query) {
        return Integer.parseInt(digest(query.getBytes(StandardCharsets.UTF_8)).substring(0,2),16)%128;
    }
    private JsonNode englishRecord(String query) {
        int bucket=bucket(query);
        return pack(String.format(Locale.ROOT,"entries-%03d.json.gz",bucket)).path(query);
    }
    public boolean knownEnglish(String query){
        if(!EducationWords.lookupValid(query))return false;
        String key=EducationWords.lookupKey(query);
        return supplements.path("en").has(key)||!englishRecord(key).isMissingNode()||wordnet.contains(key)||cached("en:"+key)!=null;
    }
    String supplementReading(String query){
        String curated=supplements.path("zh").path(query).path("pinyin").asText();
        return curated.isBlank()?schoolGlosses.path("entries").path(query).path("pinyin").asText():curated;
    }
    List<String> englishSupplementMatches(String query){
        var matches=new ArrayList<String>();
        supplements.path("en").fieldNames().forEachRemaining(word->{if(word.startsWith(query))matches.add(word);});
        return matches;
    }
    public List<String> suggestions(String prefix,int page) {
        if(!EducationWords.valid(prefix))return List.of();
        String q=EducationWords.normalize(prefix);List<String> values=new ArrayList<>();
        long skip=(Math.min(50000,Math.max(1,page))-1)*20L;
        for(JsonNode word:directoryIndex(q.substring(0,1).toUpperCase(Locale.ROOT)))if(word.asText().startsWith(q)){
            if(skip>0){skip--;continue;}values.add(word.asText());if(values.size()==21)break;
        }
        return List.copyOf(values);
    }
    private Map<String,Object> source(String name,String url,String license,String version) {
        return Map.of("name",name,"url",url,"license",license,"version",version);
    }
    private Map<String,Object> definition(String text,String language,String pos,String reading,List<?> examples) {
        return Map.of("text",text,"language",language,"partOfSpeech",pos,"reading",reading,"examples",examples);
    }
    private Lookup english(String q) {
        JsonNode record=englishRecord(q);
        JsonNode primary=wordnet.entry(q,bucket(q));
        if(record.isMissingNode()&&primary.isMissingNode())return null;
        List<Map<String,Object>> definitions=new ArrayList<>();
        for(String language:List.of("zh","en")) {
            if(language.equals("en")&&!primary.isMissingNode())continue;
            String value=record.path(language.equals("zh")?"translation":"definition").asText().replace("\\n","\n").replace("\\r","");
            for(String line:value.split("\\n"))if(!line.isBlank()&&definitions.size()<64)
                definitions.add(definition(line.strip(),language,"","",List.of()));
        }
        List<Object> forms=new ArrayList<>();
        Map<String,String> names=Map.of("p","过去式","d","过去分词","i","现在分词","3","第三人称单数","s","复数","r","比较级","t","最高级","0","原形");
        for(String part:record.path("exchange").asText().split("/")){
            int at=part.indexOf(':');if(at<1)continue;String kind=part.substring(0,at),word=part.substring(at+1);
            if(names.containsKey(kind)&&word.length()<=80)forms.add(Map.of("label",names.get(kind),"word",word));
        }
        var body=new LinkedHashMap<String,Object>();
        var provenance=new ArrayList<Map<String,Object>>();
        if(!record.isMissingNode())provenance.add(source("ECDICT","https://github.com/skywind3000/ECDICT","MIT",manifest.path("sourceBlob").asText()));
        for(JsonNode sense:primary.path("definitions")){
            var meaning=json.convertValue(sense,Map.class);
            meaning.put("source","Open English Wordnet");
            definitions.add(meaning);
        }
        if(!primary.isMissingNode())provenance.add(source(OpenEnglishWordnet.NAME,OpenEnglishWordnet.URL,OpenEnglishWordnet.LICENSE,"2025"));
        String phonetic=primary.path("phonetic").asText(record.path("phonetic").asText());
        Lookup extra=supplement(q,"en");
        if(extra!=null){
            boolean added=false;
            for(JsonNode item:extra.data().path("definitions")){
                String language=item.path("language").asText();
                if(definitions.stream().noneMatch(d->language.equals(d.get("language")))){
                    definitions.add(json.convertValue(item,Map.class));added=true;
                }
            }
            if(phonetic.isBlank()&&!extra.data().path("phonetic").asText().isBlank()){
                phonetic=extra.data().path("phonetic").asText();added=true;
            }
            if(added)for(JsonNode item:extra.data().path("sources"))provenance.add(json.convertValue(item,Map.class));
        }
        body.put("definitions",definitions);body.put("phonetic",phonetic);
        body.put("inflections",forms);body.put("sources",provenance);
        return new Lookup(json.valueToTree(body),"FOUND",false);
    }
    private Lookup supplement(String q,String language){
        JsonNode entry=supplements.path(language).path(q);
        if(entry.isMissingNode())return null;
        List<Map<String,Object>> definitions=new ArrayList<>();
        for(String definitionLanguage:List.of("zh","en")){
            String meaning=entry.path(definitionLanguage).asText();
            if(!meaning.isBlank())definitions.add(definition(meaning,definitionLanguage,entry.path("partOfSpeech").asText(),
                entry.path("pinyin").asText(),List.of()));
        }
        var provenance=new LinkedHashMap<String,Object>();provenance.put("name","本项目教学短释义");
        if(entry.hasNonNull("reference")){provenance.put("url",entry.path("reference").asText());provenance.put("name","本项目教学短释义（参考资料）");}
        var body=Map.of("definitions",definitions,"phonetic",entry.path("phonetic").asText(),"sources",List.of(provenance));
        return new Lookup(json.valueToTree(body),"FOUND",false);
    }
    private Lookup schoolGloss(String q){
        JsonNode entry=schoolGlosses.path("entries").path(q);
        if(entry.isMissingNode())return null;
        String headword=entry.path("headword").asText(q);
        var meanings=new ArrayList<Map<String,Object>>();
        for(JsonNode gloss:entry.path("glosses"))meanings.add(definition(gloss.asText(),"zh","",entry.path("pinyin").asText(),List.of()));
        String page="https://zh.wiktionary.org/wiki/"+URLEncoder.encode(headword,StandardCharsets.UTF_8);
        var body=Map.of("definitions",meanings,"sourceHeadword",headword,
            "sources",List.of(source("中文维基词典 · 释义节选",page,"CC BY-SA 4.0",schoolGlosses.path("version").asText())));
        return new Lookup(json.valueToTree(body),"FOUND",false);
    }
    public Lookup lookup(String query,String language) {
        return lookup(query,language,3200);
    }
    public Lookup lookup(String query,String language,long requestedBudget) {
        long budget=Math.max(100,Math.min(requestedBudget,10000));
        String q=language.equals("en")?EducationWords.lookupKey(query):query.strip();
        if(q.isEmpty()||q.codePointCount(0,q.length())>64||(!language.equals("zh")&&!language.equals("en"))
            ||(language.equals("en")&&!EducationWords.lookupValid(q))||(language.equals("zh")&&!q.codePoints().allMatch(c->Character.UnicodeScript.of(c)==Character.UnicodeScript.HAN)))return new Lookup(null,"NOT_FOUND",false);
        if(language.equals("en")){Lookup found=english(q);if(found!=null&&!found.data().path("definitions").isEmpty())return found;}
        if(language.equals("zh")&&chineseDefinitions!=null){JsonNode local=chineseDefinitions.lookup(q);if(local!=null)return new Lookup(local,"FOUND",false);}
        Lookup local=supplement(q,language);if(local!=null)return local;
        if(language.equals("zh")){Lookup school=schoolGloss(q);if(school!=null)return school;}
        String key=language+":"+q;JsonNode saved=cached(key);
        if(saved!=null&&!(saved.path("incomplete").asBoolean()&&budget>3200)&&Instant.now().minus(saved.path("incomplete").asBoolean()?Duration.ofMinutes(1):Duration.ofDays(30)).isBefore(Instant.parse(saved.path("retrievedAt").asText())))return new Lookup(saved,"FOUND",false);
        synchronized(misses){Miss miss=misses.get(key);if(miss!=null&&miss.until()>System.nanoTime())return new Lookup(saved,saved==null?miss.status():"FOUND",saved!=null);}
        if(!online)return new Lookup(saved,saved==null?"UNAVAILABLE":"FOUND",saved!=null);
        final JsonNode prior=saved;
        FutureTask<Lookup> task=new FutureTask<>(()->download(q,language,key,prior,budget));
        FutureTask<Lookup> existing=pending.putIfAbsent(key,task);
        if(existing==null){existing=task;if(!slots.tryAcquire()){pending.remove(key,task);return new Lookup(saved,saved==null?"UNAVAILABLE":"FOUND",saved!=null);}
            try{task.run();}finally{slots.release();pending.remove(key,task);}}
        try{return existing.get(budget+300,TimeUnit.MILLISECONDS);}catch(Exception ignored){return new Lookup(saved,saved==null?"UNAVAILABLE":"FOUND",saved!=null);}
    }
    private synchronized JsonNode cached(String key) {
        JsonNode value=memory.get(key);if(value!=null)return value;
        JsonNode newest=null;
        for(Path pool:List.of(cache,offline))try {
            Path path=pool.resolve(digest(key.getBytes(StandardCharsets.UTF_8))+".json");
            if(!Files.isRegularFile(path))continue;value=json.readTree(read(path,256_000));
            if(!validSaved(value,key))continue;
            if(newest==null||Instant.parse(value.path("retrievedAt").asText()).isAfter(Instant.parse(newest.path("retrievedAt").asText())))newest=value;
        }catch(Exception ignored){}
        if(newest!=null)remember(key,newest);return newest;
    }
    private synchronized void remember(String key,JsonNode value) {
        memory.put(key,value);while(memory.size()>96)memory.remove(memory.keySet().iterator().next());
    }
    private synchronized void persist(String key,JsonNode value) {
        remember(key,value);
        try {
            Files.createDirectories(cache);byte[] bytes=json.writeValueAsBytes(value);if(bytes.length>256_000)return;
            List<Path> files;
            try(var paths=Files.list(cache)){files=paths.filter(p->p.getFileName().toString().matches("[a-f0-9]{64}\\.json")).toList();}
            long used=0;for(Path p:files)used+=Files.size(p);
            // Reclaim only our own hashed cache files, oldest first; installed packs are never evicted.
            if(used+bytes.length>DISK_LIMIT||files.size()>=CACHE_FILES){
                var ordered=new ArrayList<>(files);ordered.sort(Comparator.comparingLong(p->p.toFile().lastModified()));
                int count=files.size();for(Path p:ordered){if(used+bytes.length<=DISK_LIMIT&&count<CACHE_FILES)break;long size=Files.size(p);Files.delete(p);used-=size;count--;}
            }
            if(Files.getFileStore(cache).getUsableSpace()<32L*1024*1024)return;
            Path destination=cache.resolve(digest(key.getBytes(StandardCharsets.UTF_8))+".json"),temp=Files.createTempFile(cache,"entry-",".tmp");
            try{Files.write(temp,bytes);Files.move(temp,destination,StandardCopyOption.REPLACE_EXISTING);}finally{Files.deleteIfExists(temp);}
        }catch(IOException ignored){ /* Read-only or full disks still allow the current response and bounded memory cache. */ }
    }
    protected Response fetch(URI uri,long timeoutMillis)throws Exception {
        if(!uri.getScheme().equals("https")||!uri.getHost().equals("kaikki.org")||uri.getUserInfo()!=null)throw new IOException("Invalid dictionary origin");
        long budget=Math.max(1,Math.min(timeoutMillis,7000));
        var request=HttpRequest.newBuilder(uri).timeout(Duration.ofMillis(budget)).header("User-Agent","XiaozhiDictionary/1.0 (+https://github.com/xinnan-tech/xiaozhi-esp32-server)").GET().build();
        var future=http.sendAsync(request,info->new LimitedBody());
        try{var response=future.get(budget,TimeUnit.MILLISECONDS);return new Response(response.statusCode(),response.body());}
        finally{if(!future.isDone())future.cancel(true);}
    }
    private synchronized List<String> sourceWords(String q,String language) {
        if(!language.equals("zh"))return List.of(q);
        int index=q.codePointAt(0)%64;
        try {
            JsonNode shard=variants.get(index);
            if(shard==null){
                try(var raw=new org.springframework.core.io.ClassPathResource(String.format(Locale.ROOT,"education/variants-%02d.json.gz",index)).getInputStream();var input=new GZIPInputStream(raw)){
                    byte[] bytes=input.readNBytes(1_000_001);if(bytes.length>1_000_000)return List.of(q);shard=json.readTree(bytes);
                }
                variants.put(index,shard);while(variants.size()>4)variants.remove(variants.keySet().iterator().next());
            }
            JsonNode choices=shard.path(q);
            if(choices.isArray()){
                List<String> values=new ArrayList<>();
                for(JsonNode choice:choices){String value=choice.asText();if(!value.isBlank()&&value.codePointCount(0,value.length())<=16&&value.codePoints().allMatch(c->Character.UnicodeScript.of(c)==Character.UnicodeScript.HAN))values.add(value);}
                if(!values.isEmpty())return List.copyOf(values);
            }
        }catch(IOException ignored){/* A missing alias pack does not change the original query. */}
        return List.of(q);
    }
    static final class LimitedBody implements HttpResponse.BodySubscriber<byte[]> {
        private final CompletableFuture<byte[]> body=new CompletableFuture<>();
        private final ByteArrayOutputStream output=new ByteArrayOutputStream();
        private Flow.Subscription subscription;
        public CompletionStage<byte[]> getBody(){return body;}
        public void onSubscribe(Flow.Subscription value){subscription=value;value.request(1);}
        public void onNext(List<ByteBuffer> buffers){
            for(ByteBuffer buffer:buffers){if(output.size()+buffer.remaining()>BODY_LIMIT){subscription.cancel();body.completeExceptionally(new IOException("Dictionary response limit"));return;}
                byte[] bytes=new byte[buffer.remaining()];buffer.get(bytes);output.writeBytes(bytes);}
            subscription.request(1);
        }
        public void onError(Throwable error){body.completeExceptionally(error);}
        public void onComplete(){body.complete(output.toByteArray());}
    }
    private static String encode(String word){return URLEncoder.encode(word,StandardCharsets.UTF_8).replace("+","%20");}
    static URI uri(String word,String language) {
        int first=word.offsetByCodePoints(0,1),second=word.offsetByCodePoints(0,Math.min(2,word.codePointCount(0,word.length())));
        String base=language.equals("zh")?"zhwiktionary/"+encode("漢語"):"dictionary/English";
        return URI.create("https://kaikki.org/"+base+"/meaning/"+encode(word.substring(0,first))+"/"+encode(word.substring(0,second))+"/"+encode(word)+".jsonl");
    }
    private Lookup download(String q,String language,String key,JsonNode prior,long budget) {
        String status="UNAVAILABLE";
        try {
            List<String> targets=sourceWords(q,language);long deadline=System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(budget);
            var combined=json.createObjectNode();var definitions=combined.putArray("definitions");var sources=combined.putArray("sources");List<String> headwords=new ArrayList<>();
            boolean incomplete=false,unavailable=false;
            for(String target:targets){
                long remaining=TimeUnit.NANOSECONDS.toMillis(deadline-System.nanoTime());if(remaining<100){incomplete=true;unavailable=true;break;}
                try{
                    Response response=fetch(uri(target,language),remaining);if(response.status()!=200){if(response.status()!=404)unavailable=true;incomplete=true;continue;}
                    JsonNode body=parse(target,language,response.body());if(body==null){incomplete=true;unavailable=true;continue;}
                    headwords.add(target);for(JsonNode definition:body.path("definitions")){if(definitions.size()>=64){incomplete=true;break;}((com.fasterxml.jackson.databind.node.ObjectNode)definition).put("headword",target);definitions.add(definition);}
                    for(JsonNode item:body.path("sources"))sources.add(item);if(!combined.has("phonetic"))combined.set("phonetic",body.path("phonetic"));
                }catch(InterruptedException e){throw e;}catch(Exception e){incomplete=true;unavailable=true;}
            }
            status=unavailable?"UNAVAILABLE":"NOT_FOUND";
            if(!definitions.isEmpty()){
                combined.put("key",key);combined.put("retrievedAt",Instant.now().toString());combined.put("sourceHeadword",String.join(" / ",headwords));combined.put("incomplete",incomplete);
                if(!headwords.equals(List.of(q)))sources.add(json.valueToTree(source("CC-CEDICT 简繁词形映射","https://www.mdbg.net/chinese/dictionary?page=cc-cedict","CC BY-SA 4.0","word-level variants")));
                persist(key,combined);return new Lookup(combined,"FOUND",false);
            }
        }catch(InterruptedException e){Thread.currentThread().interrupt();}catch(Exception ignored){ /* No raw responses or credentials in logs. */ }
        synchronized(misses){misses.put(key,new Miss(System.nanoTime()+Duration.ofSeconds(status.equals("NOT_FOUND")?300:20).toNanos(),status));while(misses.size()>128)misses.remove(misses.keySet().iterator().next());}
        return new Lookup(prior,prior==null?status:"FOUND",prior!=null);
    }
    JsonNode parse(String query,String language,byte[] bytes)throws IOException {
        if(bytes.length>BODY_LIMIT)throw new IOException("Dictionary response limit");
        List<Object> definitions=new ArrayList<>();String phonetic="";
        for(String line:new String(bytes,StandardCharsets.UTF_8).split("\\r?\\n")){
            if(line.isBlank())continue;JsonNode entry=json.readTree(line);
            String code=entry.path("lang_code").asText();
            if(!entry.path("word").asText().equals(query)||!(code.equals(language)||(language.equals("zh")&&code.equals("cmn"))))continue;
            String reading="";
            for(JsonNode sound:entry.path("sounds")){
                if(language.equals("en")&&phonetic.isEmpty())phonetic=sound.path("ipa").asText();
                if(language.equals("zh")&&reading.isEmpty()&&sound.path("tags").toString().contains("Pinyin")&&sound.path("tags").toString().contains("Mandarin"))reading=sound.path("zh_pron").asText();
            }
            String pos=entry.path("pos").asText();if(pos.equals("unknown"))pos="";
            for(JsonNode sense:entry.path("senses")){
                List<Object> examples=new ArrayList<>();
                for(JsonNode example:sense.path("examples"))if(examples.size()<2&&!example.path("text").asText().isBlank())examples.add(Map.of("text",clip(example.path("text").asText(),600),"translation",clip(example.path("translation").asText(),600)));
                for(JsonNode gloss:sense.path("glosses"))if(definitions.size()<64&&!gloss.asText().isBlank())definitions.add(definition(clip(gloss.asText(),2400),language,pos,reading,examples));
            }
        }
        if(definitions.isEmpty())return null;
        String url="https://"+(language.equals("zh")?"zh":"en")+".wiktionary.org/wiki/"+encode(query);
        return json.valueToTree(Map.of("definitions",definitions,"phonetic",phonetic,"inflections",List.of(),
            "sources",List.of(source(language.equals("zh")?"中文维基词典 / Kaikki":"English Wiktionary / Kaikki",url,"CC BY-SA / GFDL","Kaikki per-word extraction"))));
    }
    static String clip(String text,int count){return text.codePointCount(0,text.length())<=count?text:text.substring(0,text.offsetByCodePoints(0,count))+"…";}
    public Map<String,Object> info() {
        return Map.of("englishEntries",manifest==null?wordnet.size():manifest.path("entries").asInt(),"englishInstalledBytes",manifest==null?0:manifest.path("installedBytes").asLong(),
            "englishVersion",manifest==null?"oewn-2025":manifest.path("sourceBlob").asText(),"onlineEnabled",online,
            "cacheLimitBytes",DISK_LIMIT,"cacheEntryLimit",CACHE_FILES,"chineseMode",chineseDefinitions==null?"按词获取并缓存":"本地中文释义 + 按词补充","chineseLocal",chineseDefinitions==null?Map.of():chineseDefinitions.info(),"englishMode",manifest==null?"Open English Wordnet 2025":"Open English Wordnet 2025 英英释义 / ECDICT 英汉释义");
    }
}
