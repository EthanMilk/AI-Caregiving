package xiaozhi.modules.device.service;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import org.junit.jupiter.api.Test;
import xiaozhi.modules.sys.service.SysParamsService;

class S31OwnerVoiceProviderTest {
    private final SysParamsService params = mock(SysParamsService.class);
    private final S31OwnerVoiceProvider provider = new S31OwnerVoiceProvider(params, new ObjectMapper());

    @Test
    void privateAudioMayOnlyUseAnEncryptedOrLocalProvider() {
        for (String url : new String[]{"null", "http://192.0.2.1:8005/voiceprint/health?key=fixture",
                "https://manager.example.invalid?key=first&key=second", "https://manager.example.invalid"}) {
            when(params.getValue("server.voice_print", true)).thenReturn(url);
            assertFalse(provider.configured());
        }
        when(params.getValue("server.voice_print", true)).thenReturn("https://voice.example.invalid/voiceprint/health?key=fixture");
        assertTrue(provider.configured());
    }

    @Test
    void createsCanonicalWavWithoutAlteringTheMicrophoneSamples() {
        byte[] pcm = new byte[32000];
        pcm[0] = 0x34;
        pcm[1] = 0x12;
        var wav = ByteBuffer.wrap(S31OwnerVoiceProvider.wav(pcm)).order(ByteOrder.LITTLE_ENDIAN);
        assertEquals(16000, wav.getInt(24));
        assertEquals(1, wav.getShort(22));
        assertEquals(16, wav.getShort(34));
        assertEquals(32000, wav.getInt(40));
        assertEquals(0x1234, wav.getShort(44));
        assertEquals(pcm.length + 44, wav.capacity());
    }
}
