package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import static org.junit.jupiter.api.Assertions.*;

/** Explicit software acceptance against upstream data; excluded from ordinary offline tests. */
@EnabledIfSystemProperty(named="dictionary.live",matches="true")
class DictionaryLibraryOnlineTest {
    @Test void installedEnglishAndOnDemandChineseCoverWordsBeyondTeachingExamples(){
        var library=new DictionaryLibrary(new ObjectMapper(),Path.of(System.getProperty("dictionary.live.path")),true);
        assertTrue((Integer)library.info().get("englishEntries")>700_000);
        for(String word:List.of("astronomy","photosynthesis","democracy","uncharacteristically")){
            var value=library.lookup(word,"en");assertEquals("FOUND",value.status(),word);
            assertTrue(value.data().path("definitions").toString().contains("\"language\":\"zh\""),word);
        }
        for(String word:List.of("明","学习","银行","龘","海洋","不可思议")){
            var value=library.lookup(word,"zh");assertEquals("FOUND",value.status(),word);
            assertFalse(value.data().path("definitions").isEmpty(),word);
            assertTrue(value.data().at("/sources/0/license").asText().contains("CC BY-SA"),word);
            System.out.println("Verified dictionary word: "+word+"; senses="+value.data().path("definitions").size());
        }
    }
}
