package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.io.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.zip.GZIPOutputStream;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;

class ChineseDefinitionsTest {
    @TempDir Path root;private final ObjectMapper json=new ObjectMapper();
    private String hash(byte[] b)throws Exception{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));}
    private byte[] zip(Object body)throws Exception{var out=new ByteArrayOutputStream();try(var gz=new GZIPOutputStream(out)){gz.write(json.writeValueAsBytes(body));}return out.toByteArray();}
    private ChineseDefinitions source()throws Exception{
        Path p=root.resolve("chinese-definitions");Files.createDirectories(p);String word="阿";int bucket=word.codePointAt(0)%64;String name=String.format("definitions-%02d.json.gz",bucket),index=String.format("index-%02d.json.gz",bucket);byte[] b=zip(Map.of(word,Map.of("text","表示亲昵称呼的词头。","example","阿姨","sourceFile","word.json")));Files.write(p.resolve(name),b);byte[] i=zip(List.of(word));Files.write(p.resolve(index),i);
        Files.write(p.resolve("manifest.json"),json.writeValueAsBytes(Map.of("files",Map.of(name,Map.of("sha256",hash(b))),"indexes",Map.of(index,Map.of("sha256",hash(i))),"version","verified-unit-source","license","MIT","counts",Map.of("characters",1,"words",0))));return new ChineseDefinitions(json,root);
    }
    @Test void localMeaningsAreSourceAttributedAndAvoidOnlineRequests()throws Exception{
        var source=source();var library=new DictionaryLibrary(json,root,true){@Override protected Response fetch(java.net.URI u,long timeout){throw new AssertionError("Local definition must not wait for the network");}};ReflectionTestUtils.setField(library,"chineseDefinitions",source);
        assertTrue(source.known("阿"));assertFalse(source.known("明"));var found=library.lookup("阿","zh");assertEquals("FOUND",found.status());assertEquals("zh",found.data().at("/definitions/0/language").asText());assertEquals("阿姨",found.data().at("/definitions/0/examples/0/text").asText());assertEquals("MIT",found.data().at("/sources/0/license").asText());assertEquals("FULL",library.offlineState("阿","zh"));assertEquals("ALREADY_AVAILABLE",library.retainOffline("阿","zh").state());assertFalse(Files.exists(root.resolve("offline/entries")));
        var catalog=new EducationCatalog(json);ReflectionTestUtils.setField(catalog,"dictionaryLibrary",library);var entry=catalog.dictionary("阿");assertFalse(((List<?>)entry.get("dictionaryDefinitions")).isEmpty());assertEquals("表示亲昵称呼的词头。",entry.get("meaningZh"));assertEquals("",entry.get("dictionaryNotice"));
    }
    @Test void existingLocalEnglishGlossIsDisplayedWhenChineseProviderHasNoDefinition()throws Exception{
        var catalog=new EducationCatalog(json);ReflectionTestUtils.setField(catalog,"dictionaryLibrary",new DictionaryLibrary(json,root,false));var entry=catalog.dictionary("呵");var definitions=(List<Map<String,Object>>)entry.get("dictionaryDefinitions");assertFalse(definitions.isEmpty());assertTrue(definitions.stream().anyMatch(v->v.get("language").equals("en")));assertTrue(entry.get("dictionaryNotice").toString().contains("本地"));
    }
    @Test void corruptionIsNotPresentedAsARealDictionaryDefinition()throws Exception{
        source();Path p=root.resolve("chinese-definitions");try(var files=Files.list(p)){for(Path f:files.filter(v->v.toString().endsWith(".gz")).toList())Files.write(f,new byte[]{1,2});}var invalid=new ChineseDefinitions(json,root);assertNull(invalid.lookup("阿"));assertFalse(invalid.known("阿"));assertNull(invalid.lookup("../秘密"));
    }
}
