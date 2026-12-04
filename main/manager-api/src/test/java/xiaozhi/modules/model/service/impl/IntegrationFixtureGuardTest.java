package xiaozhi.modules.model.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import java.util.List;
import org.junit.jupiter.api.Test;
import xiaozhi.support.IsolatedRedisFixture;

class IntegrationFixtureGuardTest {
    @Test void productionAndImplicitDatabaseUrlsAreRejectedBeforeAnyConnection(){
        for(String value:List.of("jdbc:mysql://127.0.0.1:23306/xiaozhi_esp32_local?","jdbc:mysql://localhost:23306/xiaozhi_edu_test_20261029?","jdbc:mysql://127.0.0.1:3306/xiaozhi_edu_test_20261029?","jdbc:mysql://127.0.0.1:23306/xiaozhi_edu_test_20261029"))
            assertThrows(IllegalArgumentException.class,()->ModelConfigPersistenceTest.requireTestDatabase(value),value);
        assertThrows(IllegalArgumentException.class,()->ModelConfigPersistenceTest.requireTestDatabase(null));
    }
    @Test void businessRedisPortsCannotBeUsedByIntegrationFixtures(){
        for(String port:List.of("6379","16379","26379 ","localhost:26379"))
            assertThrows(IllegalArgumentException.class,()->IsolatedRedisFixture.requireTestPort(port),port);
        assertDoesNotThrow(()->IsolatedRedisFixture.requireTestPort("26379"));
    }
}
