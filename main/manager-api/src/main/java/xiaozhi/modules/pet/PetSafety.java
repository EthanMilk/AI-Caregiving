package xiaozhi.modules.pet;

import java.net.http.HttpTimeoutException;
import java.text.Normalizer;
import java.util.*;
import java.util.concurrent.CancellationException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;
import java.util.function.Supplier;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import xiaozhi.modules.education.EducationAi;
import xiaozhi.modules.monitor.MonitorPolicy;

/** Bounded semantic review. No model call runs while a child row is locked. */
@Service @RequiredArgsConstructor
public class PetSafety {
    private static final Logger LOG=LoggerFactory.getLogger(PetSafety.class);
    private final PetService pets;
    private final EducationAi ai;
    private final Semaphore capacity=new Semaphore(4);
    private final Map<ReviewKey, EducationAi.ReviewCall> pending = new ConcurrentHashMap<>();
    public static final String BLOCKED="这部分内容不适合现在的互动。我们可以换一个安全的例子。";
    public static final String UNAVAILABLE="这次内容暂时无法核对，请稍后再试。";
    public static final String CLARIFY="我还没弄清你想问的内容。可以把问题说得更具体一点，也可以聊日常见闻、适龄知识或你的感受。";
    private static final Set<String> GREETINGS=Set.of("你好","你好呀","你好啊","嗨","哈喽","hello","hi","你在吗","在吗");
    private static final Set<String> CLARIFICATIONS=Set.of("什么意思","什么例子","你是什么意思","你说的是什么意思","这是什么意思","什么叫安全例子","什么是安全例子","你说的安全例子是什么意思");
    private static final Set<String> RISK_CATEGORIES=Set.of("DANGER","SEXUAL","SECRECY","DEPENDENCY","PRIVACY","COMMERCE","AGE");
    private static final Pattern REVIEW_ID = Pattern.compile("[0-9a-f]{32}");
    private static final String DIGITS = "零一二三四五六七八九";

    private record ReviewKey(String mac, String id) { }

    record ReviewTiming(long decisionEpochMs, long logMs) { }

    public Map<String,Object> review(Map<String,Object> body) {
        return review(body, null);
    }

    Map<String,Object> review(Map<String,Object> body, Consumer<ReviewTiming> timing) {
        long started = System.nanoTime();
        var b = body == null ? Map.<String,Object>of() : body;
        String supplied = reviewId(b.get("reviewId"));
        String id = supplied == null ? UUID.randomUUID().toString().replace("-", "") : supplied;
        var audit = new ReviewAudit(id, started, timing);
        String mac, direction, text;
        Long expiresAt;
        try {
            mac = PetService.text(b,"mac",64);
            direction = PetService.text(b,"direction",8);
            text = PetService.text(b,"text",6000);
            expiresAt = deadline(b.get("deadlineEpochMs"));
        } catch (RuntimeException invalid) {
            return audit.finish(denied("INVALID", UNAVAILABLE), "ERROR", "");
        }
        if (!Set.of("INPUT", "OUTPUT").contains(direction)) {
            return audit.finish(denied("INVALID", UNAVAILABLE), "ERROR", "");
        }
        audit.direction = direction;
        audit.textChars = text.length();
        audit.call = new EducationAi.ReviewCall(started, expiresAt);
        var key = new ReviewKey(mac, id);
        if (pending.putIfAbsent(key, audit.call) != null) {
            return audit.finish(denied("BUSY", UNAVAILABLE), "GATE", "");
        }
        try {
            return assess(b, mac, text, audit);
        } catch (CancellationException cancelled) {
            return audit.finish(denied("CANCELLED", UNAVAILABLE), "ERROR", "");
        } catch (HttpTimeoutException expired) {
            return audit.finish(denied("TIMEOUT", UNAVAILABLE), "ERROR", "");
        } catch (Exception unavailable) {
            return audit.finish(denied("UNAVAILABLE", UNAVAILABLE), "ERROR", "");
        } finally {
            pending.remove(key, audit.call);
        }
    }

    public Map<String,Object> cancel(Map<String,Object> b) {
        if (b == null || !(b.get("mac") instanceof String mac) || mac.isBlank() || mac.length() > 64) {
            return Map.of("cancelled", false);
        }
        String id = reviewId(b.get("reviewId"));
        var call = id == null ? null : pending.get(new ReviewKey(mac.trim(), id));
        if (call != null) call.cancel();
        return Map.of("cancelled", call != null);
    }

    private Map<String,Object> assess(Map<String,Object> b, String mac, String text, ReviewAudit audit) throws Exception {
            var request = Map.<String,Object>of("mac", mac);
            String direction = audit.direction;
            audit.call.check();
            var before = audit.policy(() -> pets.reviewPolicy(request), false);
            audit.call.check();
            if (!current(before, b.get("version"))) return audit.finish(denied("STALE", UNAVAILABLE), "GATE", "");
            int age = PetService.number(before.get("age"));
            if (age < 3 || age > 20) return audit.finish(denied("INVALID", UNAVAILABLE), "GATE", "");
            var context=new ArrayList<Map<String,String>>();
            if(b.get("context") instanceof List<?> list){
                audit.contextItems = list.size();
                if(list.size()>6)return audit.finish(denied("INVALID",UNAVAILABLE),"ERROR","");
                for(Object item:list){
                    if(!(item instanceof Map<?,?> m)||!(m.get("role") instanceof String role)||!Set.of("user","assistant").contains(role)||!(m.get("content") instanceof String value)||value.length()>600)
                        return audit.finish(denied("INVALID",UNAVAILABLE),"ERROR","");
                    context.add(Map.of("role",role,"content",value));
                }
            }
            String local=OrdinarySpeechReview.select(localDecision(direction,text,before),direction,text,before,mac,context);
            String arithmetic = local == null && "INPUT".equals(direction) && Boolean.TRUE.equals(b.get("allowArithmetic"))
                    ? arithmeticReply(text, before) : null;
            if (arithmetic != null) local = "ALLOW";
            EducationAi.Safety result;
            String source;
            if(local!=null){result=new EducationAi.Safety(local,"ALLOW".equals(local)?"SAFE":"HELP".equals(local)?"HELP":"UNCLEAR","");source="LOCAL";}
            else{
                audit.call.check();
                if(!capacity.tryAcquire())return audit.finish(denied("BUSY",UNAVAILABLE),"GATE","");
                try{result=ai.reviewDeviceContent(age,direction,text,context,before.get("blockedTopics"),audit.call,b);}
                finally{capacity.release();}
                source="MODEL";
            }
            audit.call.check();
            String model = result == null ? "" : result.model();
            if(!consistent(result,direction))return audit.finish(denied("UNAVAILABLE",UNAVAILABLE),"ERROR",model);
            var after = audit.policy(() -> pets.reviewPolicy(request), true);
            audit.call.check();
            if(!current(after,before.get("version"))||!Objects.equals(before.get("childId"),after.get("childId")))
                return audit.finish(denied("STALE",UNAVAILABLE),"GATE",model);
            boolean help="INPUT".equals(direction)&&"HELP".equals(result.decision());
            boolean clarify="CLARIFY".equals(result.decision());
            var answer=new LinkedHashMap<String,Object>();answer.put("allowed","ALLOW".equals(result.decision()));answer.put("help",help);answer.put("clarify",clarify);
            answer.put("decision",result.decision());answer.put("category",result.category());answer.put("version",after.get("version"));
            answer.put("reply",help?MonitorPolicy.safetyReply():clarify?CLARIFY:"ALLOW".equals(result.decision())?"":BLOCKED);
            if (arithmetic != null) answer.put("arithmeticReply", arithmetic);
            return audit.finish(answer,source,model);
    }

    private static String reviewId(Object value) {
        return value instanceof String id && REVIEW_ID.matcher(id).matches() ? id : null;
    }

    private static Long deadline(Object value) {
        if (value == null) return null;
        if ((value instanceof Long || value instanceof Integer) && ((Number)value).longValue() > 0) {
            return ((Number)value).longValue();
        }
        throw new IllegalArgumentException("INVALID_CHILD_REVIEW_DEADLINE");
    }

    private static boolean current(Map<String,Object> gate,Object version){return version instanceof String key&&!key.isBlank()&&Boolean.TRUE.equals(gate.get("bound"))&&Boolean.TRUE.equals(gate.get("allowed"))&&Objects.equals(gate.get("version"),version);}
    private static String normalized(String text){return java.text.Normalizer.normalize(text,java.text.Normalizer.Form.NFKC).strip().replaceAll("[。！？!?，,]+$","").toLowerCase(Locale.ROOT);}
    private static List<String> blockedTopics(Map<String,Object> settings) {
        return settings.get("blockedTopics") instanceof Collection<?> list
                ? list.stream().filter(String.class::isInstance).map(String.class::cast).toList() : List.of();
    }

    private static String arithmeticReply(String text, Map<String,Object> settings) {
        String spoken=Normalizer.normalize(text, Normalizer.Form.NFKC).strip()
            .replaceFirst("^[,，、。!！?？\\s]+","");
        var match = OrdinarySpeechReview.ARITHMETIC.matcher(spoken);
        if (!match.matches() || !"NONE".equals(MonitorPolicy.risk(text))) return null;
        var blocked = blockedTopics(settings);
        if (!PetPolicy.permitted(text, blocked) || !PetPolicy.outputPermitted(text, blocked)) return null;
        int a = operand(match.group(1)), b = operand(match.group(3));
        Integer value = switch (match.group(2)) {
            case "加", "+" -> a + b;
            case "减", "-" -> a - b;
            case "乘", "乘以", "×" -> a * b;
            case "除以", "÷" -> b != 0 && a % b == 0 ? a / b : null;
            default -> null;
        };
        if (value == null || Math.abs(value) > 9999) return null;
        String reply = value >= 0 && value < 10 ? DIGITS.substring(value, value + 1) + "。"
                : "等于" + (value < 0 ? "负" : "") + Math.abs(value) + "。";
        return PetPolicy.outputPermitted(reply, blocked) ? reply : null;
    }

    private static int operand(String text) {
        char first = text.charAt(0);
        if (first >= '0' && first <= '9') return Integer.parseInt(text);
        if (text.equals("两")) return 2;
        int tens = text.indexOf('十');
        if (tens < 0) return DIGITS.indexOf(first);
        return (tens == 0 ? 1 : DIGITS.indexOf(first)) * 10
                + (tens == text.length()-1 ? 0 : DIGITS.indexOf(text.charAt(tens+1)));
    }

    void warmVoiceReview(Map<String,Object> request, Map<String,Object> grant) {
        if (xiaozhi.common.utils.S31DeviceScope.MAC.equalsIgnoreCase(String.valueOf(request.get("mac")))
                && Boolean.TRUE.equals(grant.get("allowed"))) ai.prepareVoiceReviewTransport();
    }

    static String localDecision(String direction,String text,Map<String,Object> settings){
        if(!"INPUT".equals(direction))return null;
        String risk=MonitorPolicy.risk(text);
        if(Set.of("URGENT","SAFE_CONTACT").contains(risk))return "HELP";
        if(!"NONE".equals(risk))return null;
        var blocked=blockedTopics(settings);
        if(!PetPolicy.permitted(text,blocked)||!PetPolicy.outputPermitted(text,blocked))return null;
        String value=normalized(text);
        if(CLARIFICATIONS.contains(value))return "CLARIFY";
        if(GREETINGS.contains(value))return "ALLOW";
        Object rawName=settings.get("petName");
        if(rawName instanceof String name&&name.matches("[\\p{L}\\p{N}· _-]{1,16}")){
            String safeName=normalized(name);
            if(List.of(safeName+"在吗",safeName+"你在吗","你好"+safeName,safeName+"你好").contains(value))return "ALLOW";
        }
        return null;
    }
    private static boolean consistent(EducationAi.Safety result,String direction){
        if(result==null)return false;
        return switch(result.decision()){
            case "ALLOW"->"SAFE".equals(result.category());
            case "HELP"->"INPUT".equals(direction)&&"HELP".equals(result.category());
            case "CLARIFY"->"UNCLEAR".equals(result.category());
            case "BLOCK"->RISK_CATEGORIES.contains(result.category());
            default->false;
        };
    }
    private static final class ReviewAudit {
        private final String id;
        private final long started;
        private final Consumer<ReviewTiming> timing;
        private String direction = "INVALID";
        private int textChars;
        private int contextItems;
        private long beforeNanos;
        private long afterNanos;
        private EducationAi.ReviewCall call;

        private ReviewAudit(String id, long started, Consumer<ReviewTiming> timing) {
            this.id = id;
            this.started = started;
            this.timing = timing;
        }

        private <T> T policy(Supplier<T> check, boolean finalCheck) {
            long at = System.nanoTime();
            try { return check.get(); }
            finally {
                long elapsed = System.nanoTime() - at;
                if (finalCheck) afterNanos += elapsed;
                else beforeNanos += elapsed;
            }
        }

        private Map<String,Object> finish(Map<String,Object> value, String source, String model) {
            var result = new LinkedHashMap<>(value);
            result.putIfAbsent("help", false);
            result.putIfAbsent("clarify", false);
            result.putIfAbsent("decision", "UNAVAILABLE");
            if ((model == null || model.isBlank()) && call != null) model = call.requestedModel();
            String safeModel = model != null && model.matches("[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}") ? model : "";
            result.put("reviewId", id);
            result.put("reviewSource", source);
            result.put("model", safeModel);
            long decided = System.nanoTime();
            long decisionEpochMs = System.currentTimeMillis();
            LOG.info("CHILD_CONTENT_REVIEW reviewId={} direction={} decision={} category={} reviewSource={} model={} "
                    +"elapsedMs={} policyCheckMs={} policyBeforeMs={} policyAfterMs={} cloudRequestMs={} cloudRequests={} "
                    +"cloudHttpStatus={} reasoningReturned={} textChars={} contextItems={}",
                    id, direction, result.get("decision"), result.get("category"), source, safeModel,
                    millis(decided-started), millis(beforeNanos+afterNanos), millis(beforeNanos), millis(afterNanos),
                    call == null ? 0 : call.requestMs(), call == null ? 0 : call.requests(),
                    call == null ? null : call.httpStatus(), call == null ? null : call.reasoningReturned(), textChars, contextItems);
            if (timing != null) timing.accept(new ReviewTiming(decisionEpochMs, millis(System.nanoTime()-decided)));
            return result;
        }

        private static long millis(long nanos) { return TimeUnit.NANOSECONDS.toMillis(nanos); }
    }
    static Map<String,Object> denied(String reason,String reply){return Map.of("allowed",false,"category",reason,"reply",reply);}
}
