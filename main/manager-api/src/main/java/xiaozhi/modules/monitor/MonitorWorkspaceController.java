package xiaozhi.modules.monitor;

import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;
import xiaozhi.common.utils.Result;

@RestController
@RequiredArgsConstructor
@RequestMapping("/monitor/children/{child}/workspace")
public class MonitorWorkspaceController {
    private final MonitorService monitor;
    private final MonitorWorkspace workspace;
    private final MonitorCalendarReports calendar;
    @GetMapping("/calendar")
    public Result<Object> calendar(@PathVariable String child,@RequestParam(defaultValue="current") String ageStage,
                                   @RequestParam String period,@RequestParam String date){
        return new Result<Object>().ok(monitor.view(calendar.report(child,ageStage,period,date)));
    }
    @GetMapping("/calendar/messages")
    public Result<Object> calendarMessages(@PathVariable String child,@RequestParam(defaultValue="current") String ageStage,
            @RequestParam String session,@RequestParam String evidence,@RequestParam(defaultValue="1") int page,
            @RequestParam(defaultValue="20") int limit,@RequestParam(defaultValue="true") boolean locate){
        return new Result<Object>().ok(monitor.view(calendar.messages(child,ageStage,session,evidence,page,limit,locate)));
    }
    @GetMapping("/overview")
    public Result<Object> overview(@PathVariable String child,@RequestParam(defaultValue="current") String ageStage,@RequestParam(defaultValue="7") int days) {
        return new Result<Object>().ok(monitor.view(workspace.overview(child,ageStage,days)));
    }
    @GetMapping("/{kind}")
    public Result<Object> page(@PathVariable String child,@PathVariable String kind,
      @RequestParam(defaultValue="current") String ageStage,@RequestParam(defaultValue="0") int days,
      @RequestParam(defaultValue="1") int page,@RequestParam(defaultValue="8") int limit,
      @RequestParam(required=false) String state,@RequestParam(required=false) String type,
      @RequestParam(required=false) String planId,@RequestParam(required=false) String anchor,
      @RequestParam(defaultValue="priority") String order) {
        return new Result<Object>().ok(monitor.view(workspace.page(child,kind,ageStage,days,page,limit,state,type,planId,anchor,order)));
    }
}
