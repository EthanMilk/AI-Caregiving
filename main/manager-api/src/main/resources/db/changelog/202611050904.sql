ALTER TABLE ai_pet_reminder_delivery ADD COLUMN scheduled_time varchar(5) NULL;
CREATE INDEX idx_pet_delivery_retention ON ai_pet_reminder_delivery(reminder_day);
CREATE INDEX idx_edu_offline_retention ON ai_edu_offline_view(received_at);
