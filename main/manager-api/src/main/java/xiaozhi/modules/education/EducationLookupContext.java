package xiaozhi.modules.education;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.LongSupplier;
import org.springframework.stereotype.Component;

/** Bounded recent lookup only; no conversation, answers or cross-child context. */
@Component
public class EducationLookupContext {
    private static final long TTL_MILLIS=10*60*1000L;
    private static final int CAPACITY=1024;
    private final LongSupplier clock;
    private final LinkedHashMap<String,Entry> entries=new LinkedHashMap<>(16,.75f,true);
    private record Entry(String query,long expires,Map<String,Object> mode) {}
    public EducationLookupContext(){this(System::currentTimeMillis);}
    EducationLookupContext(LongSupplier clock){this.clock=clock;}
    public synchronized String recent(String key){
        var value=entries.get(key);
        if(value==null)return null;
        if(clock.getAsLong()>=value.expires()){entries.remove(key);return null;}
        return value.query();
    }
    public synchronized void remember(String key,String query){
        if(query==null||!((!query.isEmpty()&&query.codePointCount(0,query.length())<=16
            &&query.codePoints().allMatch(c->Character.UnicodeScript.of(c)==Character.UnicodeScript.HAN))||EducationWords.lookupValid(query))){entries.remove(key);return;}
        long now=clock.getAsLong();entries.entrySet().removeIf(e->now>=e.getValue().expires());
        entries.put(key,new Entry(query,now+TTL_MILLIS,Map.of("kind","dictionary","query",query)));
        while(entries.size()>CAPACITY)entries.remove(entries.keySet().iterator().next());
    }
    public synchronized void rememberMode(String key,Map<String,Object> mode){
        Object query=mode.get("query");if(!(query instanceof String q)){entries.remove(key);return;}
        remember(key,q);var entry=entries.get(key);if(entry==null)return;
        var safe=new LinkedHashMap<String,Object>();safe.put("kind","dictionary");safe.put("query",q);
        for(String field:java.util.List.of("characterIndex","readingIndex")){
            Object value=mode.get(field);if(value instanceof Number n&&n.intValue()>=0&&n.intValue()<16)safe.put(field,n.intValue());
        }
        Object audio=mode.get("lastAudioKind");
        if(audio instanceof String name&&java.util.Set.of("word","spell","phonics","pinyin").contains(name))safe.put("lastAudioKind",audio);
        entries.put(key,new Entry(q,entry.expires(),Map.copyOf(safe)));
    }
    public synchronized Map<String,Object> recentMode(String key){return recent(key)==null?Map.of():entries.get(key).mode();}
}
