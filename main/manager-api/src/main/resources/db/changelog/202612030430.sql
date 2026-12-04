-- Keep administrator-provided demo URLs. Some older Edge seed rows use "General" as a placeholder.
UPDATE ai_tts_voice
SET voice_demo = CASE tts_voice
    WHEN 'zh-CN-XiaoxiaoNeural' THEN '/voice-samples/zh-CN-XiaoxiaoNeural-8e17d6b762.mp3'
    WHEN 'zh-CN-XiaoyiNeural' THEN '/voice-samples/zh-CN-XiaoyiNeural-61cddb107f.mp3'
    WHEN 'zh-CN-YunjianNeural' THEN '/voice-samples/zh-CN-YunjianNeural-e8be22d16e.mp3'
    WHEN 'zh-CN-YunxiaNeural' THEN '/voice-samples/zh-CN-YunxiaNeural-f8f9b5e734.mp3'
    WHEN 'zh-CN-YunxiNeural' THEN '/voice-samples/zh-CN-YunxiNeural-74264c8725.mp3'
    WHEN 'zh-CN-YunyangNeural' THEN '/voice-samples/zh-CN-YunyangNeural-726e48f328.mp3'
    WHEN 'zh-CN-liaoning-XiaobeiNeural' THEN '/voice-samples/zh-CN-liaoning-XiaobeiNeural-4aa264d518.mp3'
    WHEN 'zh-CN-shaanxi-XiaoniNeural' THEN '/voice-samples/zh-CN-shaanxi-XiaoniNeural-1b92348964.mp3'
    WHEN 'zh-HK-HiuGaaiNeural' THEN '/voice-samples/zh-HK-HiuGaaiNeural-d1bcef156d.mp3'
    WHEN 'zh-HK-HiuMaanNeural' THEN '/voice-samples/zh-HK-HiuMaanNeural-589b0bbc77.mp3'
    WHEN 'zh-HK-WanLungNeural' THEN '/voice-samples/zh-HK-WanLungNeural-b5b5f05c65.mp3'
    WHEN 'zh-TW-HsiaoChenNeural' THEN '/voice-samples/zh-TW-HsiaoChenNeural-5aee2e436a.mp3'
    WHEN 'zh-TW-HsiaoYuNeural' THEN '/voice-samples/zh-TW-HsiaoYuNeural-0f01a37520.mp3'
    WHEN 'zh-TW-YunJheNeural' THEN 'https://media.githubusercontent.com/media/Azure-Samples/Cognitive-Speech-TTS/90377935ac9a47aac148fce141d1d59bd9aca5d3/Blog-Samples/1988418/zh-TW-YunJhe.wav'
    ELSE voice_demo
END
WHERE tts_model_id = 'TTS_EdgeTTS'
  AND COALESCE(TRIM(voice_demo), '') IN ('', 'General');

UPDATE ai_tts_voice
SET voice_demo = '/voice-samples/gpt-sovits-local-taiwan-v2.wav'
WHERE tts_model_id = 'TTS_GPT_SOVITS_Local'
  AND tts_voice = 'gpt-sovits-local-taiwan-v2'
  AND COALESCE(TRIM(voice_demo), '') = '';
