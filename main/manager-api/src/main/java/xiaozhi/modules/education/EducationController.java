package xiaozhi.modules.education;

import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;
import xiaozhi.common.utils.Result;

@RestController
@RequiredArgsConstructor
@RequestMapping("/education")
public class EducationController {
    private final EducationService service;
    private final EducationCatalog catalog;
    private final EducationRuntime runtime;
    private final EducationBooks books;
    private final EducationAudio audio;
    private final CommonsEnglishAudio commonsAudio;
    private final EducationPinyinAudio pinyinAudio;
    private final DictionaryDirectory dictionaryDirectory;
    private final DictionaryDownloads dictionaryDownloads;
    private final WordLearning wordLearning;
    private final EducationOffline offline;
    @GetMapping("/children/{child}/offline") public Result<Object> offline(@PathVariable String child){return ok(offline.pack(child));}
    @PostMapping("/children/{child}/offline/sync") public Result<Object> syncOffline(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(offline.sync(child,b));}
    private Result<Object> ok(Object value){return new Result<Object>().ok(service.view(value));}
    @GetMapping("/dictionary") public Result<Object> dictionary(@RequestParam String query,@RequestParam(defaultValue="0")int reading){return ok(catalog.dictionary(query,reading));}
    @GetMapping("/dictionary/info") public Result<Object> dictionaryInfo(){return ok(catalog.dictionaryInfo());}
    @GetMapping("/dictionary/search") public Result<Object> dictionarySearch(@RequestParam String query,@RequestParam(defaultValue="zh")String language,@RequestParam(defaultValue="1")int page){return ok(catalog.dictionarySearch(query,language,page));}
    @GetMapping("/dictionary/books") public Result<Object> dictionaryBooks(){return ok(Map.of("books",dictionaryDirectory.books(),"radicals",dictionaryDirectory.radicals()));}
    @GetMapping("/dictionary/books/{book}/entries") public Result<Object> dictionaryEntries(@PathVariable String book,@RequestParam(defaultValue="")String query,@RequestParam(defaultValue="")String initial,@RequestParam(defaultValue="")String radical,@RequestParam(defaultValue="0")int strokes,@RequestParam(defaultValue="1")int page,@RequestParam(defaultValue="20")int pageSize){return ok(dictionaryDirectory.browse(book,query,initial,radical,strokes,page,pageSize));}
    @PostMapping("/dictionary/downloads/preview") public Result<Object> dictionaryPreview(@RequestBody Map<String,Object> body){return ok(dictionaryDownloads.preview(body));}
    private long dictionaryUser(){Long user=xiaozhi.modules.security.user.SecurityUser.getUserId();if(user==null)throw new xiaozhi.common.exception.RenException("请先登录");return user;}
    @PostMapping("/dictionary/downloads") public Result<Object> dictionaryDownload(@RequestBody Map<String,Object> body){return ok(dictionaryDownloads.start(dictionaryUser(),body));}
    @GetMapping("/dictionary/downloads") public Result<Object> dictionaryJobs(){return ok(dictionaryDownloads.list(dictionaryUser()));}
    @PostMapping("/dictionary/downloads/{id}/cancel") public Result<Object> cancelDictionaryDownload(@PathVariable String id){return ok(dictionaryDownloads.cancel(dictionaryUser(),id));}
    @PostMapping("/dictionary/downloads/{id}/resume") public Result<Object> resumeDictionaryDownload(@PathVariable String id){return ok(dictionaryDownloads.resume(dictionaryUser(),id));}
    @GetMapping("/pronunciation/{kind}/{word}") public Result<Object> pronunciation(@PathVariable String kind,@PathVariable String word)throws Exception{
        return ok(audio.describe(kind,word,catalog.knownEnglishWord(word)));
    }
    @GetMapping(value="/pronunciation/{kind}",params="word")
    public Result<Object> pronunciationByQuery(@PathVariable String kind,@RequestParam String word,
        @RequestParam(defaultValue="") String variant,@RequestParam(defaultValue="false") boolean preferRecording)throws Exception{
        if(!variant.isEmpty()){
            if(!"word".equals(kind)||!catalog.hasEnglishVariant(word,variant))throw new xiaozhi.common.exception.RenException("该词条没有此读音");
            return ok(audio.describeVariant(EducationWords.lookupKey(word),variant));
        }
        String key=EducationWords.lookupKey(word);
        if(preferRecording&&"word".equals(kind)&&audio.recording(key)==null&&commonsAudio.supports(key)&&catalog.knownEnglishWord(key)){
            var recording=commonsAudio.lookup(key);
            if(recording!=null)return ok(recording);
        }
        return pronunciation(kind,word);
    }
    @GetMapping("/pinyin/{key}") public Result<Object> pinyin(@PathVariable String key)throws Exception{return ok(pinyinAudio.describe(key));}
    @GetMapping("/children/{child}") public Result<Object> workspace(@PathVariable String child,@RequestParam(defaultValue="current") String ageStage){return ok(service.workspace(child,ageStage));}
    @PostMapping("/families/{family}/children") public Result<Object> child(@PathVariable String family,@RequestBody Map<String,Object>b){return ok(service.createChild(family,b));}
    @PutMapping("/children/{child}/profile") public Result<Object> profile(@PathVariable String child,@RequestBody Map<String,Object>b){service.saveProfile(child,b);return ok(null);}
    @PostMapping("/children/{child}/plans") public Result<Object> plan(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(service.savePlan(child,b));}
    @GetMapping("/children/{child}/plans") public Result<Object> plans(@PathVariable String child,
            @RequestParam(defaultValue="current") String ageStage, @RequestParam(defaultValue="1") int page,
            @RequestParam(defaultValue="10") int pageSize, @RequestParam(defaultValue="") String status,
            @RequestParam(defaultValue="") String query){return ok(service.plans(child,ageStage,page,pageSize,status,query));}
    @PostMapping("/children/{child}/plans/{plan}/publish") public Result<Object> publish(@PathVariable String child,@PathVariable String plan){service.publish(child,plan);return ok(null);}
    @PostMapping("/children/{child}/plans/pause") public Result<Object> pause(@PathVariable String child){service.pausePlan(child);return ok(null);}
    @GetMapping("/children/{child}/today") public Result<Object> today(@PathVariable String child){return ok(service.todayWeb(child));}
    @GetMapping("/children/{child}/learning-report") public Result<Object> learningReport(@PathVariable String child,@RequestParam(defaultValue="current") String ageStage,@RequestParam(defaultValue="7") int days,@RequestParam(defaultValue="") String subject){return ok(service.learningReport(child,ageStage,days,subject));}
    @PostMapping("/children/{child}/today/rebuild") public Result<Object> rebuildToday(@PathVariable String child){return ok(service.rebuildToday(child));}
    @PostMapping("/children/{child}/today/start") public Result<Object> startToday(@PathVariable String child,@RequestBody Map<String,Object> body){return ok(service.startDailyWeb(child,body));}
    @GetMapping("/children/{child}/courses") public Result<Object> courses(@PathVariable String child){return ok(service.coursesWeb(child));}
    @PostMapping("/children/{child}/courses") public Result<Object> saveCourse(@PathVariable String child,@RequestBody Map<String,Object> body){return ok(service.saveCourseWeb(child,body));}
    @PostMapping("/children/{child}/courses/{course}/publish") public Result<Object> publishCourse(@PathVariable String child,@PathVariable String course,@RequestBody Map<String,Object> body){service.publishCourseWeb(child,course,body);return ok(null);}
    @GetMapping("/children/{child}/answers/{answer}") public Result<Object> answerDetail(@PathVariable String child,@PathVariable String answer){return ok(service.answerDetail(child,answer));}
    @PostMapping("/children/{child}/runs/{run}/teaching") public Result<Object> teach(@PathVariable String child,@PathVariable String run,@RequestBody Map<String,Object> body){return ok(service.teachWeb(child,run,body));}
    @GetMapping("/children/{child}/records") public Result<Object> records(@PathVariable String child,@RequestParam(defaultValue="1")int page,@RequestParam(defaultValue="current") String ageStage){return ok(service.records(child,page,ageStage));}
    @PostMapping("/children/{child}/runs") public Result<Object> start(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(service.startWeb(child,b));}
    @GetMapping("/children/{child}/runs/{run}") public Result<Object> run(@PathVariable String child,@PathVariable String run){return ok(service.runWeb(child,run));}
    @PostMapping("/children/{child}/runs/{run}/answers") public Result<Object> answer(@PathVariable String child,@PathVariable String run,@RequestBody Map<String,Object>b){return ok(service.answerWeb(child,run,b));}
    @PostMapping("/children/{child}/runs/{run}/next") public Result<Object> next(@PathVariable String child,@PathVariable String run){return ok(service.advanceWeb(child,run));}
    @PutMapping("/children/{child}/answers/{answer}") public Result<Object> correct(@PathVariable String child,@PathVariable String answer,@RequestBody Map<String,Object>b){service.correct(child,answer,b);return ok(null);}
    @PostMapping("/children/{child}/words") public Result<Object> word(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(service.addWord(child,b));}
    @PostMapping("/children/{child}/word-lessons") public Result<Object> wordLesson(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(wordLearning.createWeb(child,b));}
    @PostMapping("/children/{child}/dictionary-activity") public Result<Object> wordActivity(@PathVariable String child,@RequestBody Map<String,Object>b){return ok(wordLearning.activity(child,b));}
    @GetMapping("/children/{child}/dictionary-activity") public Result<Object> wordActivities(@PathVariable String child,@RequestParam(defaultValue="1")int page,@RequestParam(defaultValue="current")String ageStage){return ok(wordLearning.activities(child,ageStage,page));}
    @PostMapping("/children/{child}/reviews/{review}") public Result<Object> review(@PathVariable String child,@PathVariable String review,@RequestBody Map<String,Object>b){service.reviewed(child,review,b);return ok(null);}
    @GetMapping("/children/{child}/books") public Result<Object> books(@PathVariable String child,@RequestParam(defaultValue="")String query,@RequestParam(defaultValue="current")String ageStage){return ok(service.books(child,query,ageStage));}
    @GetMapping("/children/{child}/books/online") public Result<Object> online(@PathVariable String child,@RequestParam String query){return ok(books.search(child,query));}
    @PostMapping("/children/{child}/books/import")
    public Result<Object> importBook(@PathVariable String child,@RequestParam MultipartFile file,
            @RequestParam boolean rightsConfirmed,@RequestParam(required=false)String title,@RequestParam(required=false)String author) throws Exception{
        return ok(books.importBook(child,file,rightsConfirmed,title,author));
    }
    @GetMapping("/children/{child}/books/{book}/read") public Result<Object> read(@PathVariable String child,@PathVariable String book,@RequestParam(required=false)Integer index,@RequestParam(defaultValue="current")String ageStage){return ok(service.readWeb(child,book,index,ageStage));}
    @PostMapping("/children/{child}/books/{book}/position")
    public Result<Object> readingPosition(@PathVariable String child,@PathVariable String book,@RequestBody Map<String,Object> input){
        return ok(service.saveReadingWeb(child,book,input));
    }
    @GetMapping("/children/{child}/books/{book}/access")
    public Result<Object> readingAccess(@PathVariable String child,@PathVariable String book,@RequestParam String ageStage){
        return ok(service.readingAccessWeb(child,book,ageStage));
    }
    @PostMapping("/children/{child}/books/{book}/explanation")
    public Result<Object> explainReading(@PathVariable String child, @PathVariable String book,
            @RequestParam(defaultValue="current") String ageStage, @RequestBody Map<String,Object> input) {
        return ok(service.explainReadingWeb(child, book, ageStage, input));
    }
    @GetMapping("/reading-materials/children")
    public Result<Object> readingChildren() { return ok(service.readingChildren()); }

    @GetMapping("/children/{child}/reading-materials")
    public Result<Object> readingMaterials(@PathVariable String child) { return ok(service.readingMaterials(child)); }

    @PostMapping("/children/{child}/reading-materials")
    public Result<Object> createReadingMaterial(@PathVariable String child, @RequestBody Map<String,Object> input) {
        return ok(service.createReadingMaterial(child, input));
    }

    @GetMapping("/children/{child}/reading-materials/{material}/preview")
    public Result<Object> previewReadingMaterial(@PathVariable String child, @PathVariable String material,
            @RequestParam(defaultValue="0") int index) {
        return ok(service.previewReadingMaterial(child, material, index));
    }

    @PutMapping("/children/{child}/reading-materials/{material}/publication")
    public Result<Object> publishReadingMaterial(@PathVariable String child, @PathVariable String material,
            @RequestBody(required=false) Map<String,Object> grades) {
        service.publishReadingMaterial(child, material, true, grades == null ? Map.of() : grades);
        return ok(null);
    }

    @DeleteMapping("/children/{child}/reading-materials/{material}/publication")
    public Result<Object> unpublishReadingMaterial(@PathVariable String child, @PathVariable String material) {
        service.publishReadingMaterial(child, material, false);
        return ok(null);
    }
    @DeleteMapping("/children/{child}/books/{book}") public Result<Object> deleteBook(@PathVariable String child,@PathVariable String book){service.deleteBook(child,book);return ok(null);}
    @DeleteMapping("/children/{child}/data") public Result<Object> erase(@PathVariable String child){service.erase(child);return ok(null);}
    @PostMapping("/runtime/turn") public Result<Object> turn(@RequestBody Map<String,Object>b){return ok(runtime.turn(b));}
    @PostMapping("/runtime/reading-access") public Result<Object> runtimeReadingAccess(@RequestBody Map<String,Object>b){return ok(runtime.readingAccess(b));}
    @PostMapping("/runtime/reading-position") public Result<Object> runtimeReadingPosition(@RequestBody Map<String,Object>b){return ok(runtime.readingPosition(b));}
    @PostMapping("/runtime/pronunciation") public Result<Object> runtimePronunciation(@RequestBody Map<String,Object>b)throws Exception{
        String word=EducationService.text(b,"word",64),kind=EducationService.text(b,"kind",12);
        if("pinyin".equals(kind))return ok(pinyinAudio.describe(word));
        if("word".equals(kind)&&!catalog.knownEnglishWord(word))throw new xiaozhi.common.exception.RenException("请先确认要查的英文单词");
        return ok(audio.describe(kind,word,catalog.knownEnglishWord(word)));
    }
    @PostMapping("/runtime/displayed") public Result<Object> displayed(@RequestBody Map<String,Object>b){runtime.displayed(b);return ok(null);}
}
