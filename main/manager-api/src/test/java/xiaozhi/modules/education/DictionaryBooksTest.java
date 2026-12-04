package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.io.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.zip.GZIPOutputStream;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import static org.junit.jupiter.api.Assertions.*;

class DictionaryBooksTest {
    private final ObjectMapper json=new ObjectMapper();
    @TempDir Path root;
    private String hash(byte[] bytes)throws Exception{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));}
    private byte[] gzip(Object body)throws Exception{var out=new ByteArrayOutputStream();try(var gz=new GZIPOutputStream(out)){gz.write(json.writeValueAsBytes(body));}return out.toByteArray();}
    private void install()throws Exception{
        Path folder=root.resolve("catalog-zh");Files.createDirectories(folder);var files=new LinkedHashMap<String,Object>();List<Object> all=new ArrayList<>();
        for(char c='A';c<='Z';c++){
            List<Object> rows=new ArrayList<>();if(c=='M')for(int n=0;n<105;n++)rows.add(Map.of("word",new String(Character.toChars(0x4e00+n)),"pinyin","ming2","search","ming","initial","M","radical","一","strokes",8));
            if(c=='X')rows.add(Map.of("word","学习","pinyin","xue2 xi2","search","xuexi","initial","X"));
            byte[] bytes=gzip(rows);String name="words-"+c+".json.gz";Files.write(folder.resolve(name),bytes);files.put(name,Map.of("sha256",hash(bytes),"count",rows.size()));if(c=='M')all.addAll(rows);
        }
        byte[] empty=gzip(List.of());Files.write(folder.resolve("words-OTHER.json.gz"),empty);files.put("words-OTHER.json.gz",Map.of("sha256",hash(empty),"count",0));
        byte[] chars=gzip(all);Files.write(folder.resolve("hanzi.json.gz"),chars);files.put("hanzi.json.gz",Map.of("sha256",hash(chars),"count",all.size()));
        Files.write(folder.resolve("manifest.json"),json.writeValueAsBytes(Map.of("schemaVersion",1,"version","unit-catalog-v1","hanziCount",105,"wordCount",106,"files",files,"firstGroups",Map.of("学",List.of("X")),"coverage","versioned test metadata")));
        Path en=root.resolve("ecdict");Files.createDirectories(en);var hashes=new LinkedHashMap<String,String>();int count=0;
        for(char c='a';c<='z';c++){
            List<String> words=c=='a'?List.of("apple","astronomy"):c=='b'?List.of("banana"):List.of();count+=words.size();byte[] bytes=gzip(words);String name="index-"+c+".json.gz";Files.write(en.resolve(name),bytes);hashes.put(name,hash(bytes));
            for(String word:words){int bucket=(MessageDigest.getInstance("SHA-256").digest(word.getBytes(StandardCharsets.UTF_8))[0]&255)%128;name=String.format("entries-%03d.json.gz",bucket);var body=Map.of(word,Map.of("translation","n. 释义","definition","noun. test"));bytes=gzip(body);Files.write(en.resolve(name),bytes);hashes.put(name,hash(bytes));}
        }
        Files.write(en.resolve("manifest.json"),json.writeValueAsBytes(Map.of("schemaVersion",1,"shards",128,"entries",count,"sourceBlob","unit-en-v1","files",hashes)));
    }
    private byte[] answer(String word)throws Exception{return json.writeValueAsBytes(Map.of("word",word,"lang_code","zh","senses",List.of(Map.of("glosses",List.of("可离线读取的释义")))));}
    private DictionaryLibrary online(AtomicInteger calls){return new DictionaryLibrary(json,root,true){@Override protected Response fetch(URI uri,long budget)throws Exception{calls.incrementAndGet();String path=java.net.URLDecoder.decode(uri.getRawPath(),StandardCharsets.UTF_8);String word=path.substring(path.lastIndexOf('/')+1).replace(".jsonl","");return new Response(200,answer(word));}};}
    private Map<String,Object> selection(String book){return new LinkedHashMap<>(Map.of("book",book,"query","","initial","","radical","","strokes",0,"page",1,"pageSize",20,"limit",20,"revision",book.equals("english")?"unit-en-v1":"unit-catalog-v1"));}
    private List<Map<String,Object>> rows(Map<String,Object> data){return (List<Map<String,Object>>)data.get("items");}
    private Map<String,Object> await(DictionaryDownloads jobs,long owner)throws Exception{
        long deadline=System.nanoTime()+Duration.ofSeconds(5).toNanos();while(System.nanoTime()<deadline){var list=jobs.list(owner);if(!list.isEmpty()&&!Set.of("QUEUED","RUNNING").contains(list.getFirst().get("status")))return list.getFirst();Thread.sleep(10);}fail("Offline job did not finish");return Map.of();
    }
    @Test void directoryFiltersAndRangeLimitsAreServerSideAndDoNotAcceptUrls()throws Exception{
        install();AtomicInteger calls=new AtomicInteger();var lib=online(calls);var dir=new DictionaryDirectory(json,lib,root);
        assertEquals(3,dir.books().size());assertEquals(105L,dir.browse("hanzi","","","",0,1,20).get("total"));assertEquals(20,rows(dir.browse("hanzi","","","",0,2,20)).size());assertEquals(5,rows(dir.browse("hanzi","","","",0,6,20)).size());
        assertNotEquals(rows(dir.browse("hanzi","","","",0,1,20)).getFirst(),rows(dir.browse("hanzi","","","",0,2,20)).getFirst());
        assertEquals(105L,dir.browse("hanzi","míng","M","一",8,1,20).get("total"));assertEquals(0L,dir.browse("hanzi","ming","M","一",7,1,20).get("total"));
        assertEquals(0L,dir.browse("hanzi","ming4","","",0,1,20).get("total"));
        assertEquals("学习",rows(dir.browse("words","学","","",0,1,20)).getFirst().get("word"));assertEquals("学习",rows(dir.browse("words","xuexi","","",0,1,20)).getFirst().get("word"));
        assertEquals(100,dir.batch("hanzi","","","",0,1,20,100).size());assertEquals(50,dir.batch("hanzi","","","",0,1,50,20).size());assertEquals(5,dir.batch("hanzi","","","",0,6,20,100).size());
        assertEquals(3L,dir.browse("english","","","",0,1,20).get("total"));assertEquals("banana",rows(dir.browse("english","ba","","",0,1,20)).getFirst().get("word"));assertEquals("FULL",rows(dir.browse("english","app","","",0,1,20)).getFirst().get("offline"));assertEquals(0,calls.get());
        assertThrows(RuntimeException.class,()->dir.browse("english","https://bad/","","",0,1,20));assertThrows(RuntimeException.class,()->dir.batch("hanzi","","","",0,1,20,999));assertThrows(RuntimeException.class,()->dir.browse("../../","","","",0,1,20));
        Files.write(root.resolve("catalog-zh/hanzi.json.gz"),new byte[]{1});assertThrows(RuntimeException.class,()->new DictionaryDirectory(json,lib,root).browse("hanzi","","","",0,1,20));
    }
    @Test void deliberatelySavedEntriesSurviveRestartAndOrdinaryCacheRemovalAndRespectQuota()throws Exception{
        AtomicInteger calls=new AtomicInteger();var lib=online(calls);assertEquals("SAVED",lib.retainOffline("明","zh").state());assertEquals("ALREADY_AVAILABLE",lib.retainOffline("明","zh").state());assertEquals(1,calls.get());
        try(var paths=Files.list(root.resolve("cache"))){for(Path file:paths.toList())Files.delete(file);}
        var offline=new DictionaryLibrary(json,root,false);assertEquals("FULL",offline.offlineState("明","zh"));assertEquals("FOUND",offline.lookup("明","zh").status());assertEquals(1,offline.savedCount("hanzi"));assertEquals(0,offline.savedCount("words"));
        var tiny=new DictionaryLibrary(json,root.resolve("small"),true,10){@Override protected Response fetch(URI uri,long budget)throws Exception{return new Response(200,answer("水"));}};assertEquals("FAILED",tiny.retainOffline("水","zh").state());assertEquals(0,tiny.offlineInfo().get("entries"));
    }
    @Test void offlineJobsSkipInstalledEnglishAndKeepTasksPrivateWithoutChildWrites()throws Exception{
        install();AtomicInteger calls=new AtomicInteger();var lib=online(calls);var dir=new DictionaryDirectory(json,lib,root);try(var resources=new CloseJobs(new DictionaryDownloads(json,dir,lib,root))){var jobs=resources.jobs;
            assertEquals(0L,jobs.preview(selection("english")).get("needed"));String id=jobs.start(1,selection("english")).get("id").toString();var result=await(jobs,1);assertEquals("COMPLETED",result.get("status"));assertEquals(3L,result.get("reused"));assertEquals(0,calls.get());assertTrue(jobs.list(2).isEmpty());assertThrows(RuntimeException.class,()->jobs.cancel(2,id));assertThrows(RuntimeException.class,()->jobs.resume(2,id));assertThrows(RuntimeException.class,()->jobs.list(0));
            var bad=selection("hanzi");bad.put("revision","old");assertThrows(RuntimeException.class,()->jobs.start(1,bad));
        }
    }
    @Test void cancellationIsPromptAndRestartPausesPendingJobsRatherThanStartingDownloads()throws Exception{
        install();CountDownLatch entered=new CountDownLatch(1);AtomicInteger calls=new AtomicInteger();var lib=new DictionaryLibrary(json,root,true){@Override protected Response fetch(URI uri,long budget)throws Exception{calls.incrementAndGet();entered.countDown();Thread.sleep(20000);return new Response(404,new byte[0]);}};var dir=new DictionaryDirectory(json,lib,root);
        String first;
        try(var holder=new CloseJobs(new DictionaryDownloads(json,dir,lib,root))){var jobs=holder.jobs;first=jobs.start(1,selection("hanzi")).get("id").toString();assertTrue(entered.await(1,TimeUnit.SECONDS));assertThrows(RuntimeException.class,()->jobs.start(1,selection("hanzi")));
            for(int owner=2;owner<=5;owner++)jobs.start(owner,selection("hanzi"));assertThrows(RuntimeException.class,()->jobs.start(6,selection("hanzi")));jobs.cancel(3,jobs.list(3).getFirst().get("id").toString());jobs.start(6,selection("hanzi"));jobs.cancel(1,first);assertEquals("CANCELED",await(jobs,1).get("status"));
        }
        int before=calls.get();try(var holder=new CloseJobs(new DictionaryDownloads(json,dir,lib,root))){assertEquals("PAUSED",holder.jobs.list(2).getFirst().get("status"));Thread.sleep(60);assertEquals(before,calls.get());}
        assertTrue(Files.isRegularFile(root.resolve("offline/jobs/1/"+first+".json")));
    }
    @Test void retryOnlyProcessesUnfinishedItemsAndDoesNotDuplicateSuccessfulSaves()throws Exception{
        install();var lib=new DictionaryLibrary(json,root,true){@Override protected Response fetch(URI uri,long budget)throws Exception{String path=java.net.URLDecoder.decode(uri.getRawPath(),StandardCharsets.UTF_8);String word=path.substring(path.lastIndexOf('/')+1).replace(".jsonl","");return word.equals("一")?new Response(503,new byte[0]):new Response(200,answer(word));}};var dir=new DictionaryDirectory(json,lib,root);String id;
        try(var holder=new CloseJobs(new DictionaryDownloads(json,dir,lib,root))){var jobs=holder.jobs;id=jobs.start(1,selection("hanzi")).get("id").toString();assertEquals("PARTIAL",await(jobs,1).get("status"));}
        AtomicInteger requests=new AtomicInteger();var repaired=online(requests);try(var holder=new CloseJobs(new DictionaryDownloads(json,new DictionaryDirectory(json,repaired,root),repaired,root))){holder.jobs.resume(1,id);assertEquals("COMPLETED",await(holder.jobs,1).get("status"));assertEquals(1,requests.get());int fetched=requests.get();assertEquals("COMPLETED",holder.jobs.resume(1,id).get("status"));assertEquals(fetched,requests.get());}
    }
    private record CloseJobs(DictionaryDownloads jobs)implements AutoCloseable{public void close(){jobs.close();}}
}
