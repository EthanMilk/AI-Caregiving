package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.net.URI;
import java.security.MessageDigest;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.zip.GZIPOutputStream;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;

class DictionaryLibraryTest {
    private final ObjectMapper json=new ObjectMapper();
    @TempDir Path directory;
    @Test void sourceDefinitionsCannotOverwriteCuratedChildTeachingMeaning()throws Exception {
        var baseline=new EducationCatalog(json);
        var library=new DictionaryLibrary(json,directory,false){
            @Override public Lookup lookup(String query,String language,long budget){
                return new Lookup(json.valueToTree(Map.of("definitions",List.of(Map.of(
                    "language","zh","text",query.equals("cat")?"n. 猫, 恶妇":"冗长的古文词典释义")),"sources",List.of())),"FOUND",false);
            }
        };
        var catalog=new EducationCatalog(json);ReflectionTestUtils.setField(catalog,"dictionaryLibrary",library);
        for(String word:List.of("cat","明")){
            String teaching=baseline.dictionaryForDevice(word).get("meaningZh").toString();
            assertFalse(teaching.startsWith("暂无"));
            for(var result:List.of(catalog.dictionary(word),catalog.dictionaryForDevice(word))){
                assertEquals(teaching,result.get("meaningZh"),word);
                assertFalse(((List<?>)result.get("dictionaryDefinitions")).isEmpty(),"Preserve the source dictionary for reference");
            }
        }
    }
    private byte[] entry(String word,String language)throws Exception {
        return json.writeValueAsBytes(Map.of("word",word,"lang_code",language,"pos","noun",
            "senses",List.of(Map.of("glosses",List.of(language.equals("zh")?"明亮，光线充足。":"a warm light"),
                "examples",List.of(Map.of("text","示例原文","translation","example"))))));
    }
    @Test void jsonlSelectsTheExactWordAndLanguageAndKeepsLicenseAndExamples()throws Exception {
        var library=new DictionaryLibrary(json,directory,false);
        byte[] bytes=(new String(entry("明","zh"),StandardCharsets.UTF_8)+"\n"+new String(entry("明","ja"),StandardCharsets.UTF_8)+"\n"+new String(entry("名","zh"),StandardCharsets.UTF_8)).getBytes(StandardCharsets.UTF_8);
        JsonNode value=library.parse("明","zh",bytes);
        assertEquals(1,value.path("definitions").size());assertEquals("zh",value.at("/definitions/0/language").asText());
        assertEquals("示例原文",value.at("/definitions/0/examples/0/text").asText());
        assertTrue(value.at("/sources/0/license").asText().contains("CC BY-SA"));
        assertNull(library.parse("明","en",bytes));
        assertNotNull(library.parse("warmth","en",entry("warmth","en")));
    }
    @Test void onDemandCacheSurvivesRestartAndWorksWithNetworkDisabled()throws Exception {
        AtomicInteger requests=new AtomicInteger();byte[] response=entry("明","zh");
        var online=new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis){requests.incrementAndGet();return new Response(200,response);}};
        assertEquals("FOUND",online.lookup("明","zh").status());
        assertEquals("FOUND",online.lookup("明","zh").status());assertEquals(1,requests.get());
        var offline=new DictionaryLibrary(json,directory,false);
        assertEquals("FOUND",offline.lookup("明","zh").status());assertFalse(offline.lookup("明","zh").stale());
        assertEquals("UNAVAILABLE",offline.lookup("未知","zh").status());
    }
    @Test void notFoundAndOutageAreDifferentAndBothAreBoundedNegativeCaches(){
        AtomicInteger calls=new AtomicInteger();
        var missing=new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis){calls.incrementAndGet();return new Response(404,new byte[0]);}};
        assertEquals("NOT_FOUND",missing.lookup("未收录","zh").status());assertEquals("NOT_FOUND",missing.lookup("未收录","zh").status());assertEquals(1,calls.get());
        var unavailable=new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis){return new Response(503,new byte[0]);}};
        assertEquals("UNAVAILABLE",unavailable.lookup("未收录","zh").status());
    }
    @Test void simplifiedVariantsKeepDistinctHeadwordsInsteadOfGuessingOneMeaning()throws Exception {
        List<String> requested=new ArrayList<>();
        var library=new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis)throws Exception{
            String word=java.net.URLDecoder.decode(uri.getRawPath().substring(uri.getRawPath().lastIndexOf('/')+1).replace(".jsonl",""),StandardCharsets.UTF_8);requested.add(word);return new Response(200,entry(word,"zh"));
        }};
        var result=library.lookup("发","zh");assertEquals("FOUND",result.status());assertTrue(requested.contains("發"));assertTrue(requested.contains("髮"));assertEquals(2,result.data().path("definitions").size());
        assertTrue(result.data().path("sources").toString().contains("CC-CEDICT"));
    }
    @Test void staleDefinitionsStayReadableWhenRefreshFails()throws Exception {
        byte[] bytes=entry("明","zh");
        new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis){return new Response(200,bytes);}}.lookup("明","zh");
        Path saved;try(var files=Files.list(directory.resolve("cache"))){saved=files.findFirst().orElseThrow();}
        var old=(com.fasterxml.jackson.databind.node.ObjectNode)json.readTree(Files.readAllBytes(saved));old.put("retrievedAt",Instant.now().minus(Duration.ofDays(40)).toString());Files.write(saved,json.writeValueAsBytes(old));
        var broken=new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis){return new Response(503,new byte[0]);}};
        var result=broken.lookup("明","zh");assertEquals("FOUND",result.status());assertTrue(result.stale());assertFalse(result.data().path("definitions").isEmpty());
    }
    @Test void concurrentQueriesShareOneFetchWithoutAnExecutorBacklog()throws Exception {
        AtomicInteger calls=new AtomicInteger();CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);byte[] bytes=entry("明","zh");
        var library=new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis)throws Exception{calls.incrementAndGet();entered.countDown();assertTrue(release.await(2,TimeUnit.SECONDS));return new Response(200,bytes);}};
        try(var workers=Executors.newVirtualThreadPerTaskExecutor()){
            Future<?> first=workers.submit(()->library.lookup("明","zh"));assertTrue(entered.await(1,TimeUnit.SECONDS));
            List<Future<DictionaryLibrary.Lookup>> pending=new ArrayList<>();for(int i=0;i<8;i++)pending.add(workers.submit(()->library.lookup("明","zh")));
            release.countDown();first.get(3,TimeUnit.SECONDS);for(var result:pending)assertEquals("FOUND",result.get(3,TimeUnit.SECONDS).status());
        }assertEquals(1,calls.get());
    }
    private void installEnglish()throws Exception {
        Path pack=directory.resolve("ecdict");Files.createDirectories(pack);String word="astronomy";
        byte[] digest=MessageDigest.getInstance("SHA-256").digest(word.getBytes(StandardCharsets.UTF_8));String name=String.format("entries-%03d.json.gz",(digest[0]&255)%128);
        byte[] body=json.writeValueAsBytes(Map.of(word,Map.of("translation","n. 天文学","definition","n. the study of stars","phonetic","əˈstrɒnəmi","exchange","s:astronomies")));
        var output=new java.io.ByteArrayOutputStream();try(var gzip=new GZIPOutputStream(output)){gzip.write(body);}Files.write(pack.resolve(name),output.toByteArray());
        var manifest=Map.of("schemaVersion",1,"shards",128,"entries",1,"sourceBlob","verified-test-revision","files",Map.of(name,HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(output.toByteArray()))));
        Files.write(pack.resolve("manifest.json"),json.writeValueAsBytes(manifest));
    }
    @Test void localEnglishLookupHasBilingualMeaningsInflectionsAndVerifiedShards()throws Exception {
        installEnglish();var library=new DictionaryLibrary(json,directory,false);
        var result=library.lookup("astronomy","en");assertEquals("FOUND",result.status());assertEquals(2,result.data().path("definitions").size());
        assertEquals("astronomies",result.data().at("/inflections/0/word").asText());assertTrue(library.knownEnglish("astronomy"));
        try(var paths=Files.list(directory.resolve("ecdict"))){Path file=paths.filter(p->p.toString().endsWith(".gz")).findFirst().orElseThrow();Files.write(file,new byte[]{1,2});}
        var fallback=new DictionaryLibrary(json,directory,false).lookup("astronomy","en");
        assertEquals("FOUND",fallback.status());
        assertEquals("Open English Wordnet",fallback.data().at("/definitions/0/source").asText());
        assertTrue(fallback.data().path("inflections").isEmpty());
    }
    @Test void aCleanInstallationBrowsesAndLooksUpTheBundledEnglishDictionaryOffline() {
        var library=new DictionaryLibrary(json,directory,false);
        var books=new DictionaryDirectory(json,library,directory);
        var english=books.books().stream().filter(book->"english".equals(book.get("id"))).findFirst().orElseThrow();
        assertEquals(126599L,english.get("total"));
        assertEquals("oewn-2025",english.get("revision"));
        assertTrue(books.browse("english","astronomy","","",0,1,20).get("items").toString().contains("astronomy"));
        var entry=library.lookup("astronomy","en").data();
        assertEquals("noun",entry.at("/definitions/0/partOfSpeech").asText());
        assertEquals("en",entry.at("/definitions/0/language").asText());
        assertTrue(entry.at("/sources/0/name").asText().contains("Princeton"));
        assertEquals("FULL",library.offlineState("astronomy","en"));
    }
    @Test void webAndDeviceShareDefinitionsWithoutChangingPhonicsOrStrokeCapabilities()throws Exception {
        installEnglish();var library=new DictionaryLibrary(json,directory,false);
        var catalog=new EducationCatalog(json);ReflectionTestUtils.setField(catalog,"dictionaryLibrary",library);
        var web=catalog.dictionary("astronomy");var device=catalog.dictionaryForDevice("astronomy");
        assertEquals(web.get("dictionaryDefinitions"),device.get("dictionaryDefinitions"));assertEquals("n. 天文学",device.get("meaningZh"));
        assertEquals(false,device.get("phonicsAvailable"));assertEquals("FOUND",web.get("dictionaryStatus"));
        assertTrue(((List<?>)catalog.dictionarySearch("ming","zh",1).get("items")).stream().anyMatch(v->((Map<?,?>)v).get("word").equals("明")));
        assertFalse(((List<?>)catalog.dictionarySearch("部首:氵","zh",1).get("items")).isEmpty());
        assertThrows(RuntimeException.class,()->catalog.dictionarySearch("https://attacker.test/","zh",1));
        assertTrue(((List<Map<String,Object>>)catalog.dictionarySearch("lv4","zh",1).get("items")).stream().anyMatch(v->v.get("word").equals("绿")));
        assertTrue(((List<Map<String,Object>>)catalog.dictionarySearch("míng","zh",1).get("items")).stream().anyMatch(v->v.get("word").equals("明")));
        assertFalse(((List<Map<String,Object>>)catalog.dictionarySearch("lv4","zh",1).get("items")).stream().anyMatch(v->v.get("word").equals("吕")));
    }
    @Test void unsafeKeysAndOversizedResponsesCannotCreateCacheFiles()throws Exception {
        var library=new DictionaryLibrary(json,directory,true){@Override protected Response fetch(URI uri,long timeoutMillis){throw new AssertionError("No network expected");}};
        assertEquals("NOT_FOUND",library.lookup("x".repeat(65),"en").status());
        assertThrows(java.io.IOException.class,()->library.parse("明","zh",new byte[1024*1024+1]));
        assertEquals("https",DictionaryLibrary.uri("明","zh").getScheme());assertEquals("kaikki.org",DictionaryLibrary.uri("明","zh").getHost());
        assertTrue(DictionaryLibrary.uri("can't","en").getRawPath().contains("can%27t"));
        assertFalse(Files.exists(directory.resolve("cache")));
    }
    @Test void homophoneChecksNeverInvokeFullDictionaryOrItsOnlineProvider()throws Exception {
        var local=new EducationCatalog(json){@Override public Map<String,Object> dictionary(String query){throw new AssertionError("Full online lookup is forbidden during pronunciation matching");}};
        var query=new EducationSpeech(local).resolve("名字怎么写","明",false);
        assertEquals("明",query.character());assertTrue(query.usedContext());
        var baseline=new EducationCatalog(json);
        for(String word:List.of("明","名","行","乐","绿")){
            var glyph=(Map<?,?>)((List<?>)baseline.dictionaryForDevice(word).get("characters")).getFirst();
            assertEquals(glyph.get("pinyin"),local.localCharacterPronunciation(word),word);
        }
    }
}
