package xiaozhi.modules.monitor;

import cn.hutool.json.JSONUtil;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.io.InputStream;
import java.io.ByteArrayInputStream;
import java.net.http.HttpConnectTimeoutException;
import java.net.http.HttpResponse;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import xiaozhi.modules.model.entity.ModelConfigEntity;
import xiaozhi.modules.model.service.ModelConfigService;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class MonitorAnalysisHttpTest {
    private final ObjectMapper json=new ObjectMapper();
    private final List<Map<String,Object>> evidence=List.of(Map.of("id","actual-child-id","role","CHILD","content","想和同学一起玩"));
    private MonitorAnalysisClient client(int port) {
        var models=mock(ModelConfigService.class); var model=new ModelConfigEntity();
        model.setConfigJson(JSONUtil.parseObj(Map.of("base_url","http://127.0.0.1:"+port,"api_key","local-test","model_name","primary","fallback_model_name","fallback")));
        when(models.getModelByIdFromCache("config-id")).thenReturn(model);
        return new MonitorAnalysisClient(models,json);
    }
    private String valid() throws Exception {
        return json.writeValueAsString(Map.of("schemaVersion",2,"observations",List.of(),
            "parentActions",List.of(Map.of("title","倾听情境","steps",List.of("先问是否愿意聊"),"sampleWords","想说说当时发生什么吗？","observe","留意是否舒服")),
            "childPractices",List.of(Map.of("title","自愿练习","invitation","想一起试试吗？","steps",List.of("选一句开场"),"stopRule","不想做就停下")),
            "followUpQuestions",List.of("当时在做什么？"),"reviewPlan",Map.of("timeframe","下次愿意时","signals",List.of("孩子觉得是否合适"))));
    }
    @Test void overloadUsesConfiguredFallbackAndRecordsActualModel() throws Exception {
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0); var requested=new ArrayList<String>();
        String reply=json.writeValueAsString(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",valid())))));
        server.createContext("/chat/completions",exchange->{
            requested.add(json.readTree(exchange.getRequestBody()).path("model").asText());
            boolean first=requested.size()==1; byte[] body=(first ? "{}" : reply).getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(first ? 429 : 200,body.length); exchange.getResponseBody().write(body); exchange.close();
        });
        server.start();
        try {
            var result=client(server.getAddress().getPort()).analyze("config-id","10—13 岁",evidence);
            assertEquals(List.of("primary","fallback"),requested);
            assertEquals("fallback",result.get("analysisModel"));
            assertEquals(2,result.get("schemaVersion"));
        } finally {server.stop(0);}
    }
    @Test void truncatedCompletionsCannotBePublished() throws Exception {
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        byte[] reply=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","length","message",Map.of("content",valid())))));
        server.createContext("/chat/completions",exchange->{exchange.sendResponseHeaders(200,reply.length);exchange.getResponseBody().write(reply);exchange.close();});
        server.start();
        try {
            var error=assertThrows(IllegalArgumentException.class,()->client(server.getAddress().getPort()).analyze("config-id","10—13 岁",evidence));
            assertEquals("MODEL_OUTPUT_TRUNCATED",error.getMessage());
        } finally {server.stop(0);}
    }
    @SuppressWarnings("unchecked")
    private HttpResponse<InputStream> reply(int status)throws Exception{
        var response=(HttpResponse<InputStream>)mock(HttpResponse.class);
        when(response.statusCode()).thenReturn(status);
        byte[] body=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",valid())))));
        when(response.body()).thenReturn(new ByteArrayInputStream(body));return response;
    }
    @Test void aFirstConnectTimeoutRecoversInTheSameAnalysis()throws Exception{
        var c=spy(client(1));var requested=new ArrayList<String>();var calls=new AtomicInteger();var success=reply(200);
        doAnswer(call->{requested.add(((Map<?,?>)call.getArgument(2)).get("model").toString());if(calls.incrementAndGet()==1)throw new HttpConnectTimeoutException("test-only");return success;})
            .when(c).send(anyString(),anyString(),anyMap(),anyLong());
        var result=c.analyze("config-id","10—13 岁",evidence);
        assertEquals(List.of("primary","primary"),requested);assertEquals("primary",result.get("analysisModel"));
    }
    @Test void repeatedConnectTimeoutsReachTheConfiguredFallbackWithoutQueueing()throws Exception{
        var c=spy(client(1));var requested=new ArrayList<String>();var calls=new AtomicInteger();var success=reply(200);
        doAnswer(call->{requested.add(((Map<?,?>)call.getArgument(2)).get("model").toString());if(calls.incrementAndGet()<=2)throw new HttpConnectTimeoutException("test-only");return success;})
            .when(c).send(anyString(),anyString(),anyMap(),anyLong());
        var result=c.analyze("config-id","10—13 岁",evidence);
        assertEquals(List.of("primary","primary","fallback"),requested);assertEquals("fallback",result.get("analysisModel"));
    }
    @Test void invalidAuthenticationDoesNotRetryOrChangeModels()throws Exception{
        var c=spy(client(1));doReturn(reply(401)).when(c).send(anyString(),anyString(),anyMap(),anyLong());
        var error=assertThrows(IllegalStateException.class,()->c.analyze("config-id","10—13 岁",evidence));
        assertEquals("MODEL_HTTP_401",error.getMessage());verify(c,times(1)).send(anyString(),anyString(),anyMap(),anyLong());
    }
    @Test void serviceUnavailableAlsoUsesTheConfiguredFallback()throws Exception{
        var c=spy(client(1));var replies=new ArrayDeque<HttpResponse<InputStream>>();replies.add(reply(503));replies.add(reply(200));
        doAnswer(call->replies.removeFirst()).when(c).send(anyString(),anyString(),anyMap(),anyLong());
        assertEquals("fallback",c.analyze("config-id","10—13 岁",evidence).get("analysisModel"));assertTrue(replies.isEmpty());
    }
    @Test void aStalledBodyCannotConsumeTheFallbackBudget()throws Exception{
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);var workers=Executors.newVirtualThreadPerTaskExecutor();server.setExecutor(workers);
        var release=new CountDownLatch(1);var requested=Collections.synchronizedList(new ArrayList<String>());
        byte[] body=json.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop","message",Map.of("content",valid())))));
        server.createContext("/chat/completions",exchange->{
            String model=json.readTree(exchange.getRequestBody()).path("model").asText();requested.add(model);exchange.sendResponseHeaders(200,body.length);
            try(var stream=exchange.getResponseBody()){
                if(model.equals("primary")){stream.write(body[0]);stream.flush();try{release.await(5,TimeUnit.SECONDS);}catch(InterruptedException e){Thread.currentThread().interrupt();}}
                else stream.write(body);
            }
        });server.start();
        try{
            var c=client(server.getAddress().getPort());org.springframework.test.util.ReflectionTestUtils.setField(c,"primaryAttemptSeconds",1);
            long start=System.nanoTime();assertEquals("fallback",c.analyze("config-id","10—13 岁",evidence).get("analysisModel"));
            assertTrue(TimeUnit.NANOSECONDS.toSeconds(System.nanoTime()-start)<5);assertEquals(List.of("primary","fallback"),requested);
        }finally{release.countDown();server.stop(0);workers.shutdownNow();}
    }
}
