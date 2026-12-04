package xiaozhi.modules.education;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.zip.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EducationBooksTest {
    static byte[] zip(String[][] entries)throws Exception{var output=new ByteArrayOutputStream();try(var zip=new ZipOutputStream(output)){for(var entry:entries){zip.putNextEntry(new ZipEntry(entry[0]));zip.write(entry[1].getBytes(StandardCharsets.UTF_8));zip.closeEntry();}}return output.toByteArray();}
    @Test void originalTextSurvivesParagraphSplitting(){String text="读书时可以先理解一个段落。".repeat(50);assertEquals(text,String.join("",EducationBooks.paragraphs(text)));assertTrue(EducationBooks.paragraphs(text).stream().allMatch(s->s.length()<=180));}
    @Test void malformedUtf8IsRejected(){assertThrows(RuntimeException.class,()->EducationBooks.decodeUtf8(new byte[]{(byte)0xff}));}
    @Test void archiveTraversalAndEncryptionAreRejected()throws Exception{
        assertThrows(RuntimeException.class,()->EducationBooks.epub(zip(new String[][]{{"../outside","bad"}})));
        assertThrows(RuntimeException.class,()->EducationBooks.epub(zip(new String[][]{{"META-INF/encryption.xml","encrypted"}})));
    }
    @Test void epubUsesSpineOrderAndRemovesScripts()throws Exception{
        byte[] archive=zip(new String[][]{
            {"META-INF/container.xml","<container><rootfiles><rootfile full-path=\"OPS/book.opf\"/></rootfiles></container>"},
            {"OPS/book.opf","<package><manifest><item id=\"a\" href=\"a.xhtml\"/><item id=\"b\" href=\"b.xhtml\"/></manifest><spine><itemref idref=\"b\"/><itemref idref=\"a\"/></spine></package>"},
            {"OPS/a.xhtml","<html><head><title>不是正文的书名</title><meta name=\"description\" content=\"目录元信息\"/></head><body><h2>第二章</h2><p>第二段</p><script>untrusted()</script></body></html>"},
            {"OPS/b.xhtml","<html><head><title>QA1109 EPUB</title></head><body><p>第一段</p></body></html>"}});
        String value=EducationBooks.epub(archive);assertTrue(value.indexOf("第一段")<value.indexOf("第二段"));assertFalse(value.contains("untrusted"));
        assertFalse(value.contains("不是正文的书名"));assertFalse(value.contains("QA1109 EPUB"));assertTrue(value.contains("第二章"));
    }
    @Test void xmlCannotLoadExternalEntities()throws Exception{
        byte[] archive=zip(new String[][]{{"META-INF/container.xml","<!DOCTYPE c [<!ENTITY x SYSTEM 'file:///outside'>]><container>&x;</container>"}});
        assertThrows(Exception.class,()->EducationBooks.epub(archive));
    }
}
