package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Path;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;

/** Explicit read-only acceptance for the verified installed text pack, without external requests. */
@EnabledIfSystemProperty(named="dictionary.local",matches="true")
class InstalledChineseDefinitionsTest {
    @Test void realChineseEntriesHaveChineseMeaningsInTheMainDefinitionFields()throws Exception{
        var json=new ObjectMapper();var source=new ChineseDefinitions(json,Path.of(System.getProperty("dictionary.local.root")));var library=new DictionaryLibrary(json,Path.of(System.getProperty("dictionary.local.base")),false);ReflectionTestUtils.setField(library,"chineseDefinitions",source);var catalog=new EducationCatalog(json);ReflectionTestUtils.setField(catalog,"dictionaryLibrary",library);
        assertTrue(((Number)source.info().get("characters")).intValue()>14000);assertTrue(((Number)source.info().get("words")).intValue()>270000);
        for(String word:List.of("阿","吖","明","学","学习","不可思议","一心一意")){
            assertTrue(source.known(word),word);var entry=catalog.dictionary(word);var definitions=(List<Map<String,Object>>)entry.get("dictionaryDefinitions");assertTrue(definitions.stream().anyMatch(v->v.get("language").equals("zh")&&!v.get("text").toString().isBlank()),word);assertEquals("FOUND",entry.get("dictionaryStatus"));assertFalse(entry.get("meaningZh").toString().startsWith("暂无"));assertEquals("ALREADY_AVAILABLE",library.retainOffline(word,"zh").state());System.out.println("Verified local Chinese definition: "+word);
        }
    }
}
