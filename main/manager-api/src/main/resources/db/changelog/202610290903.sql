-- Keep raw AI scores but flag large disagreements with verified reference checks.
UPDATE ai_edu_answer SET ai_status='REVIEW_REQUIRED'
WHERE ai_status='DONE' AND human_score IS NULL AND rule_score IS NOT NULL
  AND ai_score IS NOT NULL AND ABS(rule_score-ai_score)>=30;
