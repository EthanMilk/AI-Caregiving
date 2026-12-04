package xiaozhi.modules.pet;
import jakarta.servlet.http.HttpServletResponse;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.education.EducationService;
@RestController @RequiredArgsConstructor @RequestMapping("/pet")
public class PetController {
    private final PetService pets;
    private final EducationService education;
    private final PetGrowth growth;
    private final PetSafety safety;
    private final PetGames games;
    @GetMapping("/children") public Result<Object> children(){return ok(pets.children());}
    @PostMapping("/children/{child}/games") public Result<Object> game(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(games.startWeb(child,b));}
    @PostMapping("/children/{child}/games/{game}/turn") public Result<Object> gameTurn(@PathVariable String child,@PathVariable String game,@RequestBody Map<String,Object>b){return ok(games.turnWeb(child,game,b));}
    @PostMapping("/runtime/game") public Result<Object> runtimeGame(@RequestBody Map<String,Object>b){return ok(games.start(b));}
    private Result<Object> ok(Object v){return new Result<Object>().ok(education.view(v));}
    @GetMapping("/children/{child}") public Result<Object> workspace(@PathVariable String child){return ok(pets.workspace(child));}
    @GetMapping("/children/{child}/history") public Result<Object> history(@PathVariable String child,@RequestParam String kind,@RequestParam(defaultValue="1")int page){return ok(pets.history(child,kind,page));}
    @PutMapping("/children/{child}/profile") public Result<Object> save(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(pets.save(child,b));}
    @PostMapping("/children/{child}/feeds") public Result<Object> feed(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(pets.feedWeb(child,b));}
    @PostMapping("/children/{child}/feeds/{feed}/resolve") public Result<Object> resolve(@PathVariable String child,@PathVariable String feed,@RequestBody Map<String,Object>b){return ok(pets.resolve(child,feed,b));}
    @PutMapping("/children/{child}/challenges/{challenge}") public Result<Object> correct(@PathVariable String child,@PathVariable String challenge,@RequestBody Map<String,Object>b){pets.correctChallenge(child,challenge,b);return ok(null);}
    @PostMapping("/children/{child}/challenges/{challenge}/review") public Result<Object> reviewChallenge(@PathVariable String child,@PathVariable String challenge,@RequestBody Map<String,Object>b){return ok(pets.reviewChallenge(child,challenge,b));}
    @DeleteMapping("/children/{child}/memory") public Result<Object> forget(@PathVariable String child){pets.forget(child);return ok(null);}
    @DeleteMapping("/children/{child}/data") public Result<Object> erase(@PathVariable String child){pets.erase(child);return ok(null);}
    @PostMapping("/runtime/gate") public Result<Object> gate(@RequestBody Map<String,Object>b){return ok(pets.gate(b,false));}
    @PostMapping("/runtime/review")
    public Result<Object> review(@RequestBody Map<String,Object> body, HttpServletResponse response) {
        var result = ok(safety.review(body, timing -> {
            response.setHeader("X-S31-Review-Decision-Ms", Long.toString(timing.decisionEpochMs()));
            response.setHeader("X-S31-Review-Log-Ms", Long.toString(timing.logMs()));
        }));
        response.setHeader("X-S31-Review-Ready-Ms", Long.toString(System.currentTimeMillis()));
        return result;
    }
    @PostMapping("/runtime/review/cancel") public Result<Object> cancelReview(@RequestBody Map<String,Object>b){return ok(safety.cancel(b));}
    @PostMapping("/runtime/status") public Result<Object> status(@RequestBody Map<String,Object>b){
        if (Boolean.TRUE.equals(b.get("prepareVoiceReview"))) {
            var scope = new java.util.LinkedHashMap<>(pets.reviewPolicy(b));
            scope.keySet().retainAll(java.util.Set.of("bound","allowed","childId","version","monitorVersion","standalone"));
            scope.put("reviewOnly", true);
            safety.warmVoiceReview(b, scope);
            return ok(scope);
        }
        if (Boolean.TRUE.equals(b.get("prepareVoicePrefix"))) {
            var scope = pets.voicePrefix(b);
            safety.warmVoiceReview(b, scope);
            return ok(scope);
        }
        return ok(pets.gate(b,true));
    }
    @PostMapping("/runtime/receipt") public Result<Object> receipt(@RequestBody Map<String,Object>b){return ok(pets.receipt(b));}
    @PostMapping("/runtime/reminder") public Result<Object> reminder(@RequestBody Map<String,Object>b){return ok(pets.takeReminder(b));}
    @GetMapping("/children/{child}/growth") public Result<Object> growth(@PathVariable String child){return ok(growth.workspace(child));}
    @PostMapping("/children/{child}/growth/memory") public Result<Object> memory(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(growth.saveMemory(child,null,b));}
    @PutMapping("/children/{child}/growth/memory/{id}") public Result<Object> memory(@PathVariable String child,@PathVariable String id,@RequestBody Map<String,Object>b){return ok(growth.saveMemory(child,id,b));}
    @DeleteMapping("/children/{child}/growth/memory/{id}") public Result<Object> forget(@PathVariable String child,@PathVariable String id,@RequestParam(defaultValue="0") int revision){growth.deleteMemory(child,id,revision);return ok(null);}
    @PostMapping("/children/{child}/growth/followups") public Result<Object> followup(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(growth.saveFollowup(child,null,b));}
    @PutMapping("/children/{child}/growth/followups/{id}") public Result<Object> followup(@PathVariable String child,@PathVariable String id,@RequestBody Map<String,Object>b){return ok(growth.saveFollowup(child,id,b));}
}
