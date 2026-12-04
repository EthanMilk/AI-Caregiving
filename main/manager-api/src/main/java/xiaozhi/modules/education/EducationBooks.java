package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.*;
import java.net.*;
import java.net.http.*;
import java.nio.*;
import java.nio.charset.*;
import java.time.Duration;
import java.time.LocalDate;
import java.time.Period;
import java.util.*;
import java.util.zip.*;
import javax.xml.XMLConstants;
import javax.xml.parsers.DocumentBuilderFactory;
import org.jsoup.Jsoup;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;
import org.w3c.dom.*;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.monitor.ChildAgeStages;

@Service
public class EducationBooks {
    private final EducationService service;
    private final ObjectMapper json;
    private final HttpClient http;
    private final Map<String,Cached> cache=new LinkedHashMap<>();
    private long lastRequest;
    private record Cached(long at,com.fasterxml.jackson.databind.JsonNode value) {}
    @Autowired
    public EducationBooks(EducationService service,ObjectMapper json){
        this(service,json,HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build());
    }
    EducationBooks(EducationService service,ObjectMapper json,HttpClient http){
        this.service=service;this.json=json;this.http=http;
    }
    public Object search(String childId,String query){
        // Recheck the current child on every request, including cache hits.
        var child=service.child(childId,false);
        int grade=EducationService.number(service.profile(childId).get("grade"));
        int age;
        try{age=Period.between(LocalDate.parse(child.get("birth_date").toString().substring(0,10)),LocalDate.now(ChildAgeStages.ZONE)).getYears();}
        catch(RuntimeException e){throw new RenException("请先核对孩子的出生日期，再查询推荐书目");}
        if(age<3||age>20||grade<0||grade>12)throw new RenException("请先核对孩子的年龄与学习阶段，再查询推荐书目");
        String q=query==null?"":query.strip();if(q.isBlank()||q.length()>80)throw new RenException("书名或主题长度1—80字");
        synchronized(cache){
            var old=cache.get(q);if(old!=null&&System.currentTimeMillis()-old.at()<600000)return recommendations(old.value(),age,grade);
            if(System.currentTimeMillis()-lastRequest<1100)return Map.of("items",List.of(),"available",false,"message","请稍后再查询在线书目");
            lastRequest=System.currentTimeMillis();
        }
        try{
            String url="https://openlibrary.org/search.json?q="+URLEncoder.encode(q,StandardCharsets.UTF_8)+"&limit=8&fields=key";
            var response=http.send(HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofSeconds(4)).header("User-Agent","XiaozhiEducation/1.0").GET().build(),HttpResponse.BodyHandlers.ofInputStream());
            try(var stream=response.body()){
                byte[] raw=stream.readNBytes(262145);if(response.statusCode()!=200||raw.length>262144)throw new IOException();
                var docs=json.readTree(raw).path("docs");if(!docs.isArray())throw new IOException("Invalid book catalogue");
                synchronized(cache){cache.put(q,new Cached(System.currentTimeMillis(),docs));while(cache.size()>100)cache.remove(cache.keySet().iterator().next());}
                return recommendations(docs,age,grade);
            }
        }catch(Exception ignored){if(ignored instanceof InterruptedException)Thread.currentThread().interrupt();return Map.of("items",List.of(),"available",false,"message","在线书目暂不可用，可以继续使用本地书架。");}
    }
    private Object recommendations(com.fasterxml.jackson.databind.JsonNode docs,int age,int grade){
        var items=BookRecommendationPolicy.select(docs,age,grade);
        return Map.of("items",items,"available",true,"message",items.isEmpty()
            ?"当前精选书目中没有符合本次查询及孩子年龄、年级的结果，可以换一个书名或使用本地书架。"
            :"仅展示精选作品，年级建议供家长参考。书目详情不等于已取得正文或朗读授权，请先选择合适版本。");
    }
    public Object importBook(String childId,MultipartFile file,boolean rights,String bookTitle,String author) throws Exception{
        service.child(childId,true);if(!rights)throw new RenException("请确认具备在本家庭中使用该文件的权利");
        String filename=Optional.ofNullable(file.getOriginalFilename()).orElse("book.txt");
        String title=filename.replaceAll("(?i)\\.(?:txt|epub)$","").replaceAll("[\\p{Cntrl}\\\\/]","");
        if(title.isBlank())title="导入书籍";title=title.substring(0,Math.min(100,title.length()));
        if(bookTitle!=null&&!bookTitle.isBlank())title=EducationService.text(Map.of("书名",bookTitle),"书名",100);
        String credited=author==null||author.isBlank()?"家庭上传者提供":EducationService.text(Map.of("作者",author),"作者",100);
        return service.importReadingMaterial(childId,title,credited,readParagraphs(file));
    }

    public static List<String> readParagraphs(MultipartFile file) throws Exception {
        if(file.isEmpty()||file.getSize()>5*1024*1024)throw new RenException("请选择不超过5MB的UTF-8文本或无加密EPUB");
        String filename=Optional.ofNullable(file.getOriginalFilename()).orElse("");
        byte[] raw=file.getBytes();
        String body;if(filename.toLowerCase(Locale.ROOT).endsWith(".txt"))body=decodeUtf8(raw);
        else if(filename.toLowerCase(Locale.ROOT).endsWith(".epub"))body=epub(raw);else throw new RenException("第一版支持TXT与无加密EPUB");
        List<String> paragraphs=paragraphs(body);if(paragraphs.isEmpty())throw new RenException("未找到可阅读的正文");
        return paragraphs;
    }
    static String decodeUtf8(byte[] raw){try{return StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(raw)).toString().replace("\uFEFF","");}catch(CharacterCodingException e){throw new RenException("请使用UTF-8编码的TXT文件");}}
    static List<String> paragraphs(String body){
        if(body.length()>200000)throw new RenException("正文超过20万字符，请按卷拆分");
        List<String> result=new ArrayList<>();
        for(String block:body.replaceAll("[\\p{Cntrl}&&[^\\n\\r\\t]]","").split("[\\r\\n]+")){
            String value=block.replaceAll("\\s+"," ").strip();
            while(!value.isEmpty()){
                int end=Math.min(180,value.length());if(end<value.length())for(int p=end;p>60;p--)if("。！？.!?；; ".indexOf(value.charAt(p-1))>=0){end=p;break;}
                if(end<value.length()&&Character.isHighSurrogate(value.charAt(end-1)))end--;
                result.add(value.substring(0,end));value=value.substring(end).strip();
            }
            if(result.size()>2000)throw new RenException("书籍段落过多，请按卷拆分");
        }return result;
    }
    private static Document xml(byte[] bytes)throws Exception{
        var f=DocumentBuilderFactory.newInstance();f.setNamespaceAware(true);f.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING,true);
        f.setFeature("http://apache.org/xml/features/disallow-doctype-decl",true);f.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD,"");f.setAttribute(XMLConstants.ACCESS_EXTERNAL_SCHEMA,"");
        return f.newDocumentBuilder().parse(new ByteArrayInputStream(bytes));
    }
    static String epub(byte[] data)throws Exception{
        Map<String,byte[]> entries=new HashMap<>();int total=0,count=0;
        try(var zip=new ZipInputStream(new ByteArrayInputStream(data))){ZipEntry entry;
            while((entry=zip.getNextEntry())!=null){
                if(++count>250)throw new RenException("EPUB文件数量超过限制");String name=entry.getName();
                if(entry.isDirectory())continue;
                if(name.startsWith("/")||name.contains("..")||name.contains("\\"))throw new RenException("EPUB路径无效");
                if(name.equalsIgnoreCase("META-INF/encryption.xml"))throw new RenException("第一版不读取带加密标记的EPUB");
                byte[] raw=zip.readNBytes(1024*1024+1);total+=raw.length;if(raw.length>1024*1024||total>12*1024*1024)throw new RenException("EPUB解压内容超过限制");entries.put(name,raw);
            }
        }
        byte[] container=entries.get("META-INF/container.xml");if(container==null)throw new RenException("EPUB缺少目录信息");
        NodeList roots=xml(container).getElementsByTagNameNS("*","rootfile");if(roots.getLength()!=1)throw new RenException("EPUB主文档不明确");
        String packageName=((Element)roots.item(0)).getAttribute("full-path");byte[] opf=entries.get(packageName);if(opf==null)throw new RenException("EPUB主文档无效");
        Document manifest=xml(opf);Map<String,String> items=new HashMap<>();NodeList list=manifest.getElementsByTagNameNS("*","item");
        String base=packageName.contains("/")?packageName.substring(0,packageName.lastIndexOf('/')+1):"";
        for(int i=0;i<list.getLength();i++){Element item=(Element)list.item(i);String href=item.getAttribute("href");if(href.contains(":")||href.startsWith("/"))continue;
            String resolved=URI.create(base).resolve(href).normalize().getPath();if(resolved==null||resolved.startsWith("../"))continue;items.put(item.getAttribute("id"),resolved);}
        StringBuilder text=new StringBuilder();NodeList spine=manifest.getElementsByTagNameNS("*","itemref");
        for(int i=0;i<spine.getLength();i++){String name=items.get(((Element)spine.item(i)).getAttribute("idref"));if(name==null||!entries.containsKey(name))continue;
            var body=Jsoup.parse(new String(entries.get(name),StandardCharsets.UTF_8)).body();body.select("script,style,iframe,object,svg").remove();
            body.select("p,h1,h2,h3,li,br").append("\n");text.append(body.wholeText()).append('\n');if(text.length()>200000)throw new RenException("EPUB正文过长，请按卷拆分");
        }return text.toString();
    }
}
