package xiaozhi.modules.monitor;

import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.security.user.SecurityUser;

@RestController
@RequiredArgsConstructor
@RequestMapping("/monitor/children/{child}")
public class MonitorSupportController {
    private final MonitorService monitor;
    private final MonitorSupportPlans plans;
    private final MonitorPeriodReviews reviews;
    private final MonitorInbox inbox;
    private final MonitorPlanDialog dialog;
    @PostMapping("/plans/dialog") public Result<Object> generate(@PathVariable String child,@RequestBody Map<String,Object> body){
        return ok(dialog.generate(child,body,SecurityUser.getUserId()));
    }
    @GetMapping("/plans/{plan}/dialog") public Result<Object> dialog(@PathVariable String child,@PathVariable String plan){
        return ok(dialog.detail(child,plan,SecurityUser.getUserId()));
    }
    @GetMapping("/plans/{plan}/messages") public Result<Object> messages(@PathVariable String child,@PathVariable String plan,
            @RequestParam String session,@RequestParam String evidence,@RequestParam(defaultValue="1") int page,
            @RequestParam(defaultValue="20") int limit,@RequestParam(defaultValue="true") boolean locate){
        return ok(dialog.messages(child,plan,session,evidence,page,limit,locate,SecurityUser.getUserId()));
    }
    private Result<Object> ok(Object value){return new Result<Object>().ok(monitor.view(value));}
    @GetMapping("/reports/{report}/plan-draft") public Result<Object> suggestion(@PathVariable String child,@PathVariable String report){return ok(plans.suggestion(monitor.child(child,true),report,SecurityUser.getUserId()));}
    @GetMapping("/reviews") public Result<Object> reviews(@PathVariable String child,@RequestParam(defaultValue="current") String ageStage){var c=monitor.child(child,false);return ok(reviews.list(c,SecurityUser.getUserId(),ChildAgeStages.resolve(c,ageStage)));}
    @GetMapping("/reviews/{review}/plan-draft") public Result<Object> adjustment(@PathVariable String child,@PathVariable String review){return ok(reviews.suggestion(monitor.child(child,true),review,SecurityUser.getUserId()));}
    @PostMapping("/plans/{plan}/review") public Result<Object> review(@PathVariable String child,@PathVariable String plan){return ok(reviews.queue(monitor.child(child,true),plan,SecurityUser.getUserId()));}
    @GetMapping("/inbox") public Result<Object> inbox(@PathVariable String child){return ok(inbox.list(monitor.child(child,false),SecurityUser.getUserId()));}
    @PutMapping("/inbox/{id}") public Result<Object> inbox(@PathVariable String child,@PathVariable String id,@RequestBody Map<String,Object>b){inbox.update(monitor.child(child,true),id,SecurityUser.getUserId(),b);return ok(null);}
}
