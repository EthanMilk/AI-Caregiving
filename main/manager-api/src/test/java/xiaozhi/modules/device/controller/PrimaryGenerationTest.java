package xiaozhi.modules.device.controller;
import org.junit.jupiter.api.Test;
import xiaozhi.common.exception.RenException;
import static org.junit.jupiter.api.Assertions.*;
class PrimaryGenerationTest {
    @Test void acceptsTheLongStringFormatReturnedByThisApi() {
        assertEquals(2L,DeviceController.primaryGeneration("2"));
        assertEquals(2L,DeviceController.primaryGeneration(2));
        assertEquals(9007199254740993L,DeviceController.primaryGeneration("9007199254740993"));
        assertNull(DeviceController.primaryGeneration(null));
    }
    @Test void rejectsFractionsOverflowAndUnexpectedTypes() {
        for(Object value:new Object[]{1.5,"-1","0","9223372036854775808",true,"2e1"})
            assertThrows(RenException.class,()->DeviceController.primaryGeneration(value));
    }
}
