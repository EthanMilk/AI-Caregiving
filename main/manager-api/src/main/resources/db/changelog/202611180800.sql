-- Preserve existing voice IDs, including presets previously registered by an administrator.
INSERT INTO ai_tts_voice (id, tts_model_id, name, tts_voice, languages, sort)
SELECT MD5(CONCAT('siliconflow-cosyvoice2-', preset.code)), 'TTS_CosyVoiceSiliconflow',
       preset.label, CONCAT('FunAudioLLM/CosyVoice2-0.5B:', preset.code), '中文', preset.position
FROM (
    SELECT 'claire' AS code, 'Claire · 温柔女声' AS label, 1 AS position
    UNION ALL SELECT 'diana', 'Diana · 欢快女声', 2
    UNION ALL SELECT 'anna', 'Anna · 沉稳女声', 3
    UNION ALL SELECT 'bella', 'Bella · 热情女声', 4
    UNION ALL SELECT 'alex', 'Alex · 沉稳男声', 5
    UNION ALL SELECT 'benjamin', 'Benjamin · 低沉男声', 6
    UNION ALL SELECT 'charles', 'Charles · 磁性男声', 7
    UNION ALL SELECT 'david', 'David · 欢快男声', 8
) AS preset
WHERE NOT EXISTS (
    SELECT 1 FROM ai_tts_voice existing
    WHERE existing.tts_model_id = 'TTS_CosyVoiceSiliconflow'
      AND existing.tts_voice = CONCAT('FunAudioLLM/CosyVoice2-0.5B:', preset.code)
);

UPDATE ai_tts_voice SET name = 'Alex · 沉稳男声'
WHERE id = 'TTS_CosyVoiceSiliconflow0001' AND name = 'CosyVoice男声'
  AND tts_voice = 'FunAudioLLM/CosyVoice2-0.5B:alex';
UPDATE ai_tts_voice SET name = 'Bella · 热情女声'
WHERE id = 'TTS_CosyVoiceSiliconflow0002' AND name = 'CosyVoice女声'
  AND tts_voice = 'FunAudioLLM/CosyVoice2-0.5B:bella';
