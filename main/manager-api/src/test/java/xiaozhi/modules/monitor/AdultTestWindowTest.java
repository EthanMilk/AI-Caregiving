package xiaozhi.modules.monitor;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import static org.junit.jupiter.api.Assertions.*;

class AdultTestWindowTest {
    static final String CHILD="c".repeat(32), MAC="30:ed:a0:2b:76:d0";
    static final Instant NOW=Instant.parse("2026-10-30T00:00:00Z");
    static final Map<String,Object> ADULT=Map.of("id",CHILD,"nickname","联调档案（成人模拟）");
    @TempDir Path directory;

    Path settings(Instant start,Instant end)throws Exception {
        Path file=directory.resolve("window.properties");
        Files.writeString(file,"childId="+CHILD+"\ndeviceMac="+MAC+"\nstartsAt="+start+"\nexpiresAt="+end+"\n");
        return file;
    }
    @Test void disabledByDefaultAndDeviceCannotSupplyItsOwnExemption() {
        assertTrue(AdultTestWindow.disabled().expiresAt(ADULT,MAC,NOW).isEmpty());
    }
    @Test void windowMatchesOneAdultFixtureAndOneDevice()throws Exception {
        var window=new AdultTestWindow(settings(NOW.minusSeconds(1),NOW.plusSeconds(3600)).toString());
        assertEquals(NOW.plusSeconds(3600),window.expiresAt(ADULT,MAC,NOW).orElseThrow());
        assertTrue(window.expiresAt(Map.of("id","d".repeat(32),"nickname","成人模拟"),MAC,NOW).isEmpty());
        assertTrue(window.expiresAt(ADULT,"30:ed:a0:2b:76:d1",NOW).isEmpty());
        assertTrue(window.expiresAt(Map.of("id",CHILD,"nickname","孩子"),MAC,NOW).isEmpty());
    }
    @Test void startEndAndMaximumDurationAreEnforced()throws Exception {
        for(Instant[] bounds:new Instant[][]{
                {NOW.plusSeconds(1),NOW.plusSeconds(3600)},
                {NOW.minusSeconds(3600),NOW},
                {NOW,NOW}, {NOW,NOW.minusSeconds(1)},
                {NOW.minusSeconds(1),NOW.plusSeconds(86400)}}) {
            assertTrue(new AdultTestWindow(settings(bounds[0],bounds[1]).toString()).expiresAt(ADULT,MAC,NOW).isEmpty());
        }
        assertTrue(new AdultTestWindow(settings(NOW,NOW.plusSeconds(86400)).toString()).expiresAt(ADULT,MAC,NOW).isPresent());
    }
    @Test void invalidOrUnavailableOperatorSettingsFailClosed()throws Exception {
        Path file=directory.resolve("invalid.properties");
        var window=new AdultTestWindow(file.toString());
        assertTrue(window.expiresAt(ADULT,MAC,NOW).isEmpty());
        for(String content:new String[]{"expiresAt=forever","childId=*\ndeviceMac=*","\\uZZZZ","x".repeat(4097)}) {
            Files.writeString(file,content);
            assertTrue(window.expiresAt(ADULT,MAC,NOW).isEmpty());
        }
    }
    @Test void revocationAndExpiryTakeEffectWithoutRestartingTheServer()throws Exception {
        Path file=settings(NOW.minusSeconds(1),NOW.plusSeconds(3600));
        var window=new AdultTestWindow(file.toString());
        assertTrue(window.expiresAt(ADULT,MAC,NOW).isPresent());
        assertTrue(window.expiresAt(ADULT,MAC,NOW.plusSeconds(3600)).isEmpty());
        Files.writeString(file,"expiresAt=revoked\n");
        assertTrue(window.expiresAt(ADULT,MAC,NOW).isEmpty());
    }
}
