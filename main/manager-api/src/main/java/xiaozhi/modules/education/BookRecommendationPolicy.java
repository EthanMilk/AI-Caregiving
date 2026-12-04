package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.*;

/** General catalogue results are not evidence of suitability for a child. */
final class BookRecommendationPolicy {
    private BookRecommendationPolicy() {}
    private record Book(String id,String title,String author,int minAge,int maxAge,
                        int minGrade,int maxGrade,String reason) {}
    // Exact works, rather than title keywords: adaptations and similarly named
    // adult books must not inherit these recommendations. Ranges are editorial
    // guidance, not a certification of every translation/edition or reading level.
    private static final List<Book> BOOKS=List.of(
        new Book("/works/OL108735W","彼得兔的故事 · The Tale of Peter Rabbit","Beatrix Potter",3,8,0,3,
            "短篇图画故事；低龄孩子建议由家长选择图画版本并陪读。"),
        new Book("/works/OL138052W","爱丽丝漫游奇境 · Alice's Adventures in Wonderland","Lewis Carroll",7,14,2,8,
            "想象与语言游戏；建议先由家长选择适合阅读能力的译本或节选。"),
        new Book("/works/OL18417W","绿野仙踪 · The Wonderful Wizard of Oz","L. Frank Baum",7,13,2,7,
            "友谊与冒险；含惊险情节，建议家长先选版本并陪读。"),
        new Book("/works/OL69612W","秘密花园 · The Secret Garden","Frances Hodgson Burnett",9,15,4,9,
            "自然、成长与友谊；可结合人物变化讨论，先由家长选择版本。"),
        new Book("/works/OL77746W","绿山墙的安妮 · Anne of Green Gables","Lucy Maud Montgomery",10,17,5,10,
            "成长与表达；建议结合实际阅读能力分章阅读。"),
        new Book("/works/OL52267W","时间机器 · The Time Machine","H. G. Wells",12,20,7,12,
            "科幻想象与社会议题；含冲突情节，适合在家长或教师引导下讨论。"),
        new Book("/works/OL66554W","傲慢与偏见 · Pride and Prejudice","Jane Austen",14,20,9,12,
            "人物判断与社会背景；建议选择适合语言能力的版本并讨论人物动机。")
    );
    static List<Map<String,Object>> select(JsonNode docs,int age,int grade){
        if(!docs.isArray())return List.of();
        Set<String> found=new HashSet<>();
        for(var row:docs)found.add(row.path("key").asText());
        List<Map<String,Object>> result=new ArrayList<>();
        for(var book:BOOKS){
            if(!found.contains(book.id())||age<book.minAge()||age>book.maxAge()
                    ||grade<book.minGrade()||grade>book.maxGrade())continue;
            var item=new LinkedHashMap<String,Object>();
            item.put("id",book.id());item.put("title",book.title());item.put("author",book.author());
            item.put("minAge",book.minAge());item.put("maxAge",book.maxAge());
            item.put("minGrade",book.minGrade());item.put("maxGrade",book.maxGrade());
            item.put("readable",false);item.put("url","https://openlibrary.org"+book.id());
            item.put("source","Open Library 在线书目 · 精选作品");item.put("reason",book.reason());
            result.add(Collections.unmodifiableMap(item));
        }
        return List.copyOf(result);
    }
}
