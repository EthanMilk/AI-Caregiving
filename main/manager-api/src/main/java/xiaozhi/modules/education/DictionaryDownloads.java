package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import jakarta.annotation.PreDestroy;
import java.io.*;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** One bounded worker for deliberate public dictionary saves. No child data or device operations. */
@Component
public class DictionaryDownloads {
    private final ObjectMapper json;
    private final DictionaryDirectory directory;
    private final DictionaryLibrary library;
    private final Path root;
    private final ArrayBlockingQueue<Job> queue=new ArrayBlockingQueue<>(4);
    private final Map<String,Job> active=new HashMap<>();
    private final Thread worker;
    private volatile boolean closing;
    private volatile Job running;
    private static final Set<String> UNFINISHED=Set.of("QUEUED","RUNNING");
    private record Selection(String book,String query,String initial,String radical,int strokes,int page,int pageSize,int limit){}
    private static class Job {
        String id,book,revision,status,createdAt,updatedAt;long owner;
        List<String> words=new ArrayList<>();Map<String,Map<String,Object>> results=new LinkedHashMap<>();
        volatile boolean cancel;
    }
    @Autowired public DictionaryDownloads(ObjectMapper json,DictionaryDirectory directory,DictionaryLibrary library,@Value("${education.dictionary.directory:data/dictionaries}")String path){this(json,directory,library,Path.of(path));}
    DictionaryDownloads(ObjectMapper json,DictionaryDirectory directory,DictionaryLibrary library,Path path){
        this.json=json;this.directory=directory;this.library=library;root=path.toAbsolutePath().normalize().resolve("offline/jobs");
        worker=new Thread(this::run,"dictionary-offline-save");worker.setDaemon(true);worker.start();
    }
    private String text(Map<String,Object> body,String key,int max){Object value=body.get(key);String s=value==null?"":value.toString().strip();if(s.length()>max)throw new RenException("离线保存参数过长");return s;}
    private int number(Map<String,Object> body,String key,int fallback){try{Object value=body.get(key);return value==null?fallback:Integer.parseInt(value.toString());}catch(Exception e){throw new RenException("请核对保存数量和页码");}}
    private Selection select(Map<String,Object> body){return new Selection(text(body,"book",12),text(body,"query",64),text(body,"initial",8),text(body,"radical",2),number(body,"strokes",0),number(body,"page",1),number(body,"pageSize",20),number(body,"limit",20));}
    private List<String> words(Selection s){return directory.batch(s.book,s.query,s.initial,s.radical,s.strokes,s.page,s.pageSize,s.limit);}
    public Map<String,Object> preview(Map<String,Object> body){
        Selection s=select(body);List<String> words=words(s);long available=words.stream().filter(w->library.offlineState(w,s.book.equals("english")?"en":"zh").equals("FULL")).count();
        return Map.of("book",s.book,"revision",directory.revision(s.book),"count",words.size(),"available",available,"needed",words.size()-available,"estimatedBytes",(words.size()-available)*8000,"pool",library.offlineInfo());
    }
    public synchronized Map<String,Object> start(long owner,Map<String,Object> body){
        requireOwner(owner);Selection s=select(body);
        if(!directory.revision(s.book).equals(text(body,"revision",80)))throw new RenException("目录版本已更新，请重新确认保存范围");
        if(active.values().stream().anyMatch(j->j.owner==owner))throw new RenException("已有保存任务，请先完成或取消");
        List<String> selected=words(s);if(selected.isEmpty())throw new RenException("当前范围没有可保存的词条");
        Job job=new Job();job.id=UUID.randomUUID().toString().replace("-","");job.owner=owner;job.book=s.book;job.revision=directory.revision(s.book);job.status="QUEUED";job.createdAt=Instant.now().toString();job.words=selected;
        enqueue(job);return view(job);
    }
    private void requireOwner(long owner){if(owner<=0)throw new RenException("请先登录");}
    private Path folder(long owner){requireOwner(owner);return root.resolve(Long.toString(owner));}
    private Path path(long owner,String id){if(!id.matches("[a-f0-9]{32}"))throw new RenException("保存任务不存在");return folder(owner).resolve(id+".json");}
    private void enqueue(Job job){
        if(closing||queue.remainingCapacity()==0)throw new RenException("离线保存队列繁忙，请稍后重试");
        job.cancel=false;job.status="QUEUED";write(job);active.put(job.id,job);
        if(!queue.offer(job)){active.remove(job.id);job.status="PAUSED";write(job);throw new RenException("离线保存队列繁忙，请稍后重试");}
        trim(job.owner);
    }
    private Map<String,Object> view(Job job){
        long saved=job.results.values().stream().filter(v->v.get("state").equals("SAVED")).count(),reused=job.results.values().stream().filter(v->v.get("state").equals("ALREADY_AVAILABLE")).count();
        var value=new LinkedHashMap<String,Object>();value.put("id",job.id);value.put("book",job.book);value.put("revision",job.revision);value.put("status",job.status);value.put("createdAt",job.createdAt);value.put("updatedAt",job.updatedAt==null?job.createdAt:job.updatedAt);value.put("total",job.words.size());value.put("processed",job.results.size());value.put("saved",saved);value.put("reused",reused);value.put("failed",job.results.size()-saved-reused);value.put("results",new LinkedHashMap<>(job.results));value.put("pool",library.offlineInfo());return value;
    }
    private void write(Job job){
        job.updatedAt=Instant.now().toString();Path file=path(job.owner,job.id);
        try{Files.createDirectories(file.getParent());var node=json.valueToTree(view(job));((com.fasterxml.jackson.databind.node.ObjectNode)node).put("owner",job.owner).set("words",json.valueToTree(job.words));byte[] bytes=json.writeValueAsBytes(node);if(bytes.length>256_000)throw new IOException();Path temp=Files.createTempFile(file.getParent(),"job-",".tmp");try{Files.write(temp,bytes);Files.move(temp,file,StandardCopyOption.REPLACE_EXISTING);}finally{Files.deleteIfExists(temp);}}
        catch(IOException e){throw new RenException("任务无法保存，请检查磁盘空间");}
    }
    private Job read(long owner,String id){
        requireOwner(owner);Job present=active.get(id);if(present!=null){if(present.owner!=owner)throw new RenException("保存任务不存在");return present;}
        Path file=path(owner,id);
        try{if(Files.isSymbolicLink(file)||Files.size(file)>256_000)throw new IOException();JsonNode node=json.readTree(Files.readAllBytes(file));if(node.path("owner").asLong()!=owner||!node.path("id").asText().equals(id)||node.path("words").size()>100)throw new IOException();
            Job job=new Job();job.owner=owner;job.id=id;job.book=node.path("book").asText();job.revision=node.path("revision").asText();job.status=node.path("status").asText();job.createdAt=node.path("createdAt").asText();job.updatedAt=node.path("updatedAt").asText();for(JsonNode word:node.path("words"))job.words.add(word.asText());
            job.results=json.convertValue(node.path("results"),new com.fasterxml.jackson.core.type.TypeReference<LinkedHashMap<String,Map<String,Object>>>(){});
            if(UNFINISHED.contains(job.status)){job.status="PAUSED";write(job);}return job;
        }catch(IOException e){throw new RenException("保存任务不存在或已不可读取");}
    }
    public synchronized List<Map<String,Object>> list(long owner){
        List<Map<String,Object>> values=new ArrayList<>();for(Path p:files(owner))try{values.add(view(read(owner,p.getFileName().toString().replace(".json",""))));}catch(RenException ignored){}
        values.sort(Comparator.comparing(v->v.get("createdAt").toString(),Comparator.reverseOrder()));return values.stream().limit(20).toList();
    }
    private List<Path> files(long owner){Path folder=folder(owner);if(!Files.isDirectory(folder))return List.of();try(var paths=Files.list(folder)){return paths.filter(p->p.getFileName().toString().matches("[a-f0-9]{32}\\.json")).sorted(Comparator.comparingLong((Path p)->p.toFile().lastModified()).reversed()).limit(40).toList();}catch(IOException e){throw new RenException("任务记录暂时无法读取");}}
    private void trim(long owner){int count=0;for(Path p:files(owner)){String id=p.getFileName().toString().replace(".json","");if(active.containsKey(id))continue;if(++count>20)try{Files.deleteIfExists(p);}catch(IOException ignored){}}}
    public synchronized Map<String,Object> cancel(long owner,String id){
        Job job=read(owner,id);if(!UNFINISHED.contains(job.status))return view(job);
        job.cancel=true;if(queue.remove(job)){active.remove(id);job.status="CANCELED";write(job);}else if(running==job){worker.interrupt();}return view(job);
    }
    public synchronized Map<String,Object> resume(long owner,String id){
        Job job=read(owner,id);if(UNFINISHED.contains(job.status))return view(job);
        if(job.status.equals("COMPLETED"))return view(job);
        if(active.values().stream().anyMatch(j->j.owner==owner))throw new RenException("已有保存任务，请先完成或取消");
        job.results.entrySet().removeIf(e->!Set.of("SAVED","ALREADY_AVAILABLE").contains(e.getValue().get("state")));enqueue(job);return view(job);
    }
    private void run(){
        while(!closing){Job job=null;try{
            job=queue.take();synchronized(this){running=job;if(job.cancel){finish(job,"CANCELED");continue;}job.status="RUNNING";write(job);}
            for(String word:job.words){synchronized(this){if(job.cancel||closing)break;if(job.results.containsKey(word))continue;}
                DictionaryLibrary.Retained result=library.retainOffline(word,job.book.equals("english")?"en":"zh");
                synchronized(this){if(job.cancel||closing||Thread.currentThread().isInterrupted())break;job.results.put(word,Map.of("state",result.state(),"reason",result.reason(),"bytes",result.bytes()));write(job);}
            }
            synchronized(this){finish(job,closing?"PAUSED":job.cancel?"CANCELED":job.results.values().stream().anyMatch(v->Set.of("FAILED","PARTIAL").contains(v.get("state")))?"PARTIAL":"COMPLETED");}
        }catch(InterruptedException ignored){if(job!=null)synchronized(this){finish(job,closing?"PAUSED":"CANCELED");}}
        catch(Exception ignored){if(job!=null)synchronized(this){try{finish(job,"ERROR");}catch(Exception failure){active.remove(job.id);running=null;}}}
        finally{Thread.interrupted();}}
    }
    private void finish(Job job,String status){job.status=status;try{write(job);}finally{active.remove(job.id);if(running==job)running=null;}}
    @PreDestroy public void close(){closing=true;worker.interrupt();try{worker.join(1500);}catch(InterruptedException e){Thread.currentThread().interrupt();}synchronized(this){for(Job job:queue){job.status="PAUSED";try{write(job);}catch(Exception ignored){}}queue.clear();active.clear();}}
}
