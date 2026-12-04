-- Preserve original speech transcriptions when a guardian corrects a misrouted command.
ALTER TABLE ai_pet_challenge ADD COLUMN asr_content varchar(1000) NULL AFTER content;
UPDATE ai_pet_challenge SET asr_content=content WHERE content IS NOT NULL;
-- Add the explicit curriculum constraint to existing snapshots of this exact question.
UPDATE ai_pet_challenge
SET step_json=JSON_SET(step_json,'$.requiredText','明')
WHERE lesson_id='primary-pinyin' AND JSON_UNQUOTE(JSON_EXTRACT(step_json,'$.question'))='请说一个包含明的词语。';
UPDATE ai_pet_challenge
SET ai_status='REVIEW_REQUIRED',feedback=CONCAT('题目必要条件未满足，需监护成员核对转写与作答。',COALESCE(feedback,''))
WHERE JSON_UNQUOTE(JSON_EXTRACT(step_json,'$.requiredText'))='明' AND content IS NOT NULL
AND content NOT LIKE '%明%' AND score>=80 AND ai_status='DONE';
