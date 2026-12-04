package xiaozhi.modules.education;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
class StoryOrdinalChoiceTest {
 @Test void existingChoiceFormsRemainSupported(){
  for(String value:new String[]{"选一","选择一","我选一","我选择一","第一项","我第一项","选1"})assertEquals(1,EducationRuntime.storyOrdinalChoice(value),value);
  for(String value:new String[]{"选二","选择二","我选二","我选择二","第二项","我第二项","选2"})assertEquals(2,EducationRuntime.storyOrdinalChoice(value),value);
 }
 @Test void naturalOrdinalsSelectTheCurrentTwoOptions(){
  for(String value:new String[]{"选择第一个","选第一个","我选择第一个","第一个","选第一项","选择第1个"})assertEquals(1,EducationRuntime.storyOrdinalChoice(value),value);
  for(String value:new String[]{"选择第二个","选第二个","我选择第二个","第二个","选第二项","选择第2个"})assertEquals(2,EducationRuntime.storyOrdinalChoice(value),value);
 }
 @Test void negationsLexicalQuestionsAndExtraClausesDoNotSelect(){
  for(String value:new String[]{"不要选择第一个","不选二","我不选择第一个","为什么选择第一个","选择第一个吗","选一还是二","先不要选一","选择第一个然后第二个","或选择一","第三个","第十一个","选择第一个苹果"})assertEquals(0,EducationRuntime.storyOrdinalChoice(value),value);
 }
 @Test void observedFirstAsrUsesTheExistingNormalizer(){
  assertEquals(1,EducationRuntime.storyOrdinalChoice(LearningIntents.normalize("选择第一个。")));
  assertEquals(2,EducationRuntime.storyOrdinalChoice(LearningIntents.normalize("请选择第二个吧。")));
  assertEquals(0,EducationRuntime.storyOrdinalChoice(LearningIntents.normalize("不要选择第一个。")));
  assertEquals(0,EducationRuntime.storyOrdinalChoice(LearningIntents.normalize("选择第一个吗？")));
 }
}
