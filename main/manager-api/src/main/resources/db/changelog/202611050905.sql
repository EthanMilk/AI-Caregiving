ALTER TABLE ai_pet_followup
 ADD COLUMN invited_mac varchar(17) NULL,
 ADD COLUMN invited_session varchar(160) NULL,
 ADD COLUMN invited_until datetime(3) NULL;
-- Old invitations have no device/session proof. Ask afresh rather than attach
-- a later conversation's words to them; preserve all existing observations.
UPDATE ai_pet_followup SET status='PLANNED',revision=revision+1
 WHERE status='INVITED' AND invited_session IS NULL;
