package xiaozhi.modules.monitor;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import lombok.RequiredArgsConstructor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.bind.annotation.*;
import xiaozhi.common.utils.Result;

@RestController
@RequiredArgsConstructor
@RequestMapping("/monitor")
public class MonitorController {
    private static final Logger LOG=LoggerFactory.getLogger(MonitorController.class);
    private static final long HISTORY_BUDGET_MS=150;
    private static final ThreadPoolExecutor HISTORY_READS=new ThreadPoolExecutor(
        0,2,30,TimeUnit.SECONDS,new SynchronousQueue<>(),
        Thread.ofPlatform().daemon().name("monitor-approved-history-",0).factory());
    private final MonitorService service;
    private final xiaozhi.modules.device.service.DeviceDiagnosticsService diagnostics;
    private Result<Object> ok(Object data) { return new Result<Object>().ok(service.view(data)); }
    @GetMapping("/families") public Result<Object> families() { return ok(service.families()); }
    @PostMapping("/families") public Result<Object> createFamily(@RequestBody Map<String,Object> b) { return ok(service.createFamily(b)); }
    @GetMapping("/families/{family}") public Result<Object> family(@PathVariable String family) { return ok(service.family(family)); }
    @PostMapping("/families/{family}/invites") public Result<Object> invite(@PathVariable String family, @RequestBody Map<String,Object> b) { return ok(service.invite(family,b)); }
    @PostMapping("/invitations/accept") public Result<Object> accept(@RequestBody Map<String,Object> b) { return ok(service.acceptInvite(b)); }
    @DeleteMapping("/families/{family}/members/{user}") public Result<Object> remove(@PathVariable String family,@PathVariable long user) { service.removeMember(family,user); return ok(null); }
    @GetMapping("/families/{family}/audit") public Result<Object> audit(@PathVariable String family) { return ok(service.auditLog(family)); }
    @PostMapping("/families/{family}/children") public Result<Object> createChild(@PathVariable String family,@RequestBody Map<String,Object> b) { return ok(service.createChild(family,b)); }
    @GetMapping("/children/{child}") public Result<Object> detail(@PathVariable String child,@RequestParam(defaultValue="true") boolean includeHistory,@RequestParam(defaultValue="current") String ageStage) { return ok(service.detail(child,includeHistory,ageStage)); }
    @GetMapping("/children/{child}/reports") public Result<Object> reports(@PathVariable String child,@RequestParam(defaultValue="1") int page,@RequestParam(defaultValue="1") int limit,@RequestParam(required=false) String anchor,@RequestParam(defaultValue="current") String ageStage,@RequestParam(defaultValue="0") int days) { return ok(service.reports(child,page,limit,anchor,ageStage,days)); }
    @GetMapping("/children/{child}/sessions") public Result<Object> sessions(@PathVariable String child,@RequestParam(defaultValue="1") int page,@RequestParam(defaultValue="5") int limit,@RequestParam(defaultValue="current") String ageStage,@RequestParam(defaultValue="all") String filter,@RequestParam(defaultValue="0") int days) { return ok(service.sessions(child,page,limit,ageStage,filter,days)); }
    @GetMapping("/children/{child}/devices/{mac}/diagnostics") public Result<Object> diagnostics(@PathVariable String child,@PathVariable String mac) throws Exception {
        service.checkDeviceDiagnosticsAccess(child,mac); return new Result<Object>().ok(diagnostics.readAuthorized(mac));
    }
    @GetMapping("/children/{child}/age-stages") public Result<Object> stages(@PathVariable String child,@RequestParam(defaultValue="current") String ageStage) {return ok(service.ageStages(child,ageStage));}
    @PutMapping("/children/{child}/age-stages/{stage}") public Result<Object> stage(@PathVariable String child,@PathVariable String stage,@RequestBody Map<String,Object> b) {return ok(service.saveAgeStage(child,stage,b));}
    @PostMapping("/children/{child}/binding") public Result<Object> bind(@PathVariable String child,@RequestBody Map<String,Object> b) { service.bind(child,b); return ok(null); }
    @PutMapping("/children/{child}/consent") public Result<Object> consent(@PathVariable String child,@RequestBody Map<String,Object> b) { service.consent(child,b); return ok(null); }
    @GetMapping("/children/{child}/sessions/{session}/evidence") public Result<Object> evidence(@PathVariable String child,@PathVariable String session) { return ok(service.evidence(child,session)); }
    @GetMapping("/children/{child}/sessions/{session}/messages") public Result<Object> messages(@PathVariable String child,@PathVariable String session,@RequestParam(defaultValue="1") int page,@RequestParam(defaultValue="20") int limit,@RequestParam(required=false) String anchor) { return ok(service.messages(child,session,page,limit,anchor)); }
    @PutMapping("/children/{child}/events/{event}") public Result<Object> correct(@PathVariable String child,@PathVariable String event,@RequestBody Map<String,Object> b) { service.correct(child,event,b); return ok(null); }
    @PostMapping("/children/{child}/sessions/{session}/report") public Result<Object> report(@PathVariable String child,@PathVariable String session) { service.requestReport(child,session); return ok(null); }
    @PostMapping("/children/{child}/plans") public Result<Object> plan(@PathVariable String child,@RequestBody Map<String,Object> b) { return ok(service.plan(child,b)); }
    @PostMapping("/children/{child}/plans/{plan}/publish") public Result<Object> publish(@PathVariable String child,@PathVariable String plan,@RequestBody(required=false) Map<String,Object> b) { service.publish(child,plan,b!=null&&b.containsKey("expectedRevision")?MonitorService.number(b.get("expectedRevision")):null); return ok(null); }
    @PostMapping("/children/{child}/plans/pause") public Result<Object> pausePlan(@PathVariable String child) { service.pausePlan(child); return ok(null); }
    @PostMapping("/children/{child}/feedback") public Result<Object> feedback(@PathVariable String child,@RequestBody Map<String,Object> b) { service.feedback(child,b); return ok(null); }
    @PutMapping("/children/{child}/attention/{id}") public Result<Object> attention(@PathVariable String child,@PathVariable String id,@RequestBody Map<String,Object> b) { service.handleAttention(child,id,b); return ok(null); }
    @PutMapping("/children/{child}/alerts/{alert}") public Result<Object> alert(@PathVariable String child,@PathVariable String alert,@RequestBody Map<String,Object> b) { service.alert(child,alert,b); return ok(null); }
    @DeleteMapping("/children/{child}/data") public Result<Object> erase(@PathVariable String child) { service.erase(child,false); return ok(null); }
    @DeleteMapping("/children/{child}") public Result<Object> delete(@PathVariable String child) { service.erase(child,true); return ok(null); }
    // These endpoints require the server credential, never a parent's access token.
    @GetMapping("/runtime/device/{mac}") public Result<Object> runtime(@PathVariable String mac) { return ok(service.runtime(mac)); }
    @PostMapping("/runtime/turn")
    public Result<Object> turn(@RequestBody Map<String,Object> b) {
        long started=System.nanoTime();
        var authorized=service.prepareTurn(b);
        long committed=System.nanoTime();
        var result=authorized;
        String history="SKIPPED";
        if(Boolean.TRUE.equals(authorized.get("record"))){
            Future<Map<String,Object>> pending=null;
            try {
                // Keep the admitted turn independent of an optional read.
                // The worker only mutates its own copy of the response.
                pending=HISTORY_READS.submit(()->service.withApprovedTurnHistory(new LinkedHashMap<>(authorized)));
                result=pending.get(HISTORY_BUDGET_MS,TimeUnit.MILLISECONDS);
                history="LOADED";
            } catch(InterruptedException error) {
                Thread.currentThread().interrupt();
                history="INTERRUPTED";
            } catch(TimeoutException error) {
                history="TIMEOUT";
            } catch(RejectedExecutionException error) {
                history="BUSY";
            } catch(ExecutionException error) {
                history="UNAVAILABLE";
            } finally {
                if(pending!=null&&!pending.isDone())pending.cancel(true);
            }
        }
        LOG.info(
                "MONITOR_RUNTIME_TURN eventId={} gateMs={} historyMs={} history={}",
                MonitorService.text(b,"eventId",64), (committed-started)/1_000_000,
                (System.nanoTime()-committed)/1_000_000,history);
        return ok(result);
    }
    @PostMapping("/runtime/authorize-device") public Result<Object> authorizeDevice(@RequestBody Map<String,Object> b) { return ok(service.authorizeDevice(b)); }
    @PostMapping("/runtime/reply") public Result<Object> reply(@RequestBody Map<String,Object> b) { service.reply(b); return ok(null); }
    @PostMapping("/runtime/delivery") public Result<Object> delivery(@RequestBody Map<String,Object> b) { return ok(service.delivery(b)); }
}
