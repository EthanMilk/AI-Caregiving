package xiaozhi.support;

import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class FreshEducationTestDatabaseTest {
    static final String SCHEMA="xiaozhiedufresh202611160123456789abcdef0123456789abcdef",TOKEN="1".repeat(64);
    static Map<String,String> env(){return new HashMap<>(Map.of("EDU_TEST_JDBC_URL","jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?useUnicode=true&characterEncoding=UTF-8&serverTimezone=Asia/Shanghai&allowPublicKeyRetrieval=true&useSSL=false",
        "EDU_TEST_NAMESPACE",SCHEMA,"EDU_TEST_OWNER_TOKEN",TOKEN,"EDU_TEST_JDBC_USER","edufix_0123456789abcdef","EDU_TEST_JDBC_PASSWORD","synthetic-only"));}
    static class FakeDatabase {
        String actual=SCHEMA,state="AVAILABLE",owner="",hash=FreshEducationTestDatabase.sha(TOKEN);long rows;
        String actualUser="edufix_0123456789abcdef@localhost";
        List<String> grants=List.of("GRANT USAGE ON *.* TO 'edufix_0123456789abcdef'@'localhost'","GRANT ALL PRIVILEGES ON `"+SCHEMA+"`.* TO 'edufix_0123456789abcdef'@'localhost'");
        boolean loseCas;List<String> writes=new ArrayList<>();int selectedDatabase;
        JdbcTemplate db=mock(JdbcTemplate.class,invocation->{
            String method=invocation.getMethod().getName();Object[] args=invocation.getArguments();
            String sql=args.length>0&&args[0] instanceof String text?text:"";
            if(method.equals("queryForObject")){
                if(sql.equals("SELECT DATABASE()")){selectedDatabase++;return actual;}
                if(sql.equals("SELECT CURRENT_USER()"))return actualUser;
                if(sql.startsWith("SELECT COUNT(*)"))return rows;
            }
            if(method.equals("queryForList")){
                if(sql.equals("SHOW GRANTS"))return grants;
                if(sql.equals(FreshEducationTestDatabase.TABLES_SELECT))return List.of(FreshEducationTestDatabase.OWNER_TABLE,"ai_monitor_family","ai_device","ai_agent");
                if(sql.equals(FreshEducationTestDatabase.OWNER_SELECT))return List.of(Map.of("namespace",SCHEMA,"token_sha256",hash,"state",state,"owner_jvm",owner));
            }
            if(method.equals("update")){
                writes.add(sql);
                if(sql.equals(FreshEducationTestDatabase.CLAIM_SQL)){
                    if(loseCas||!state.equals("AVAILABLE"))return 0;
                    state="CLAIMED";owner=(String)args[1];return 1;
                }
                if(sql.equals(FreshEducationTestDatabase.CONSUME_SQL)){state="CONSUMED";return 1;}
            }
            return RETURNS_DEFAULTS.answer(invocation);
        });
    }
    @Test void absentConfigurationRejectsBeforeConnecting(){
        AtomicInteger connects=new AtomicInteger();
        assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquireConfigured(Map.of(),c->{connects.incrementAndGet();throw new AssertionError();},"jvm"));
        assertEquals(0,connects.get());
    }
    @Test void everyOldFixedNamespaceAndUnsafeUrlRejectsBeforeConnecting(){
        var invalid=List.of(
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_pet_completion_test_20261116",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_pet_acceptance_fix_20261116_1329",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_pet_test_20261029",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_edu_test_20261029",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_edu_test_20261029_eightstages",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_edu_journey_test_20261116",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_esp32_local",
            "jdbc:mysql://localhost:23306/"+SCHEMA,
            "jdbc:mysql://127.0.0.1:3306/"+SCHEMA,
            "jdbc:mysql://synthetic:secret@127.0.0.1:23306/"+SCHEMA,
            "jdbc:mysql://127.0.0.1:23306/%78iaozhiedufresh202611160123456789abcdef0123456789abcdef",
            "jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?allowMultiQueries=true",
            "jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?sessionVariables=sql_mode=0",
            "jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?useSSL=false&useSSL=false");
        for(String url:invalid){var env=env();env.put("EDU_TEST_JDBC_URL",url);AtomicInteger connects=new AtomicInteger();
            assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquireConfigured(env,c->{connects.incrementAndGet();throw new AssertionError();},"jvm"));
            assertEquals(0,connects.get());}
    }
    @Test void missingOwnerTokenAndNamespaceDoNotConnect(){
        for(String key:List.of("EDU_TEST_OWNER_TOKEN","EDU_TEST_NAMESPACE","EDU_TEST_JDBC_USER","EDU_TEST_JDBC_PASSWORD")){
            var env=env();env.remove(key);AtomicInteger connects=new AtomicInteger();
            assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquireConfigured(env,c->{connects.incrementAndGet();throw new AssertionError();},"jvm"));
            assertEquals(0,connects.get());
        }
    }
    @Test void actualDatabaseMismatchRejectsWithoutMutation(){
        FakeDatabase fake=new FakeDatabase();fake.actual="xiaozhi_esp32_local";
        assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquire(FreshEducationTestDatabase.Config.from(env()),fake.db,"jvm"));
        assertEquals(1,fake.selectedDatabase);assertTrue(fake.writes.isEmpty());
    }
    @Test void sharedCredentialsAndCrossSchemaPrivilegesCannotReachCleanup(){
        var shared=env();shared.put("EDU_TEST_JDBC_USER","xiaozhi_local");
        assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.Config.from(shared));
        for(boolean differentUser:List.of(false,true)){
            FakeDatabase fake=new FakeDatabase();
            if(differentUser)fake.actualUser="xiaozhi_local@localhost";
            else fake.grants=List.of("GRANT ALL PRIVILEGES ON *.* TO 'edufix_0123456789abcdef'@'localhost'");
            assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquire(FreshEducationTestDatabase.Config.from(env()),fake.db,"jvm"));
            assertTrue(fake.writes.isEmpty());
        }
    }
    @Test void oldRowsOrIncorrectClaimTokenNeverPermitCleanup(){
        for(boolean wrongToken:List.of(false,true)){
            FakeDatabase fake=new FakeDatabase();if(wrongToken)fake.hash="f".repeat(64);else fake.rows=1;
            assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquire(FreshEducationTestDatabase.Config.from(env()),fake.db,"jvm"));
            assertTrue(fake.writes.isEmpty());
        }
    }
    @Test void atomicCasLoserNeverGetsAClaim(){
        FakeDatabase fake=new FakeDatabase();fake.loseCas=true;
        assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquire(FreshEducationTestDatabase.Config.from(env()),fake.db,"jvm"));
        assertEquals(List.of(FreshEducationTestDatabase.CLAIM_SQL),fake.writes);
    }
    @Test void aSecondJvmAndLaterRerunCannotReuseTheNamespace(){
        FakeDatabase fake=new FakeDatabase();var config=FreshEducationTestDatabase.Config.from(env());
        var first=FreshEducationTestDatabase.acquire(config,fake.db,"jvm-one");
        assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquire(config,fake.db,"jvm-two"));
        first.beforeReset();first.close();assertEquals("CONSUMED",fake.state);
        assertThrows(IllegalStateException.class,first::beforeReset);
        assertThrows(IllegalStateException.class,()->FreshEducationTestDatabase.acquire(config,fake.db,"jvm-one"));
        assertEquals(List.of(FreshEducationTestDatabase.CLAIM_SQL,FreshEducationTestDatabase.CONSUME_SQL),fake.writes);
    }
    @Test void cleanupRechecksActualDatabaseAndCurrentOwner(){
        FakeDatabase fake=new FakeDatabase();var claim=FreshEducationTestDatabase.acquire(FreshEducationTestDatabase.Config.from(env()),fake.db,"jvm");
        fake.actual="xiaozhi_pet_completion_test_20261116";
        assertThrows(IllegalStateException.class,claim::beforeReset);
        fake.actual=SCHEMA;fake.owner="other-jvm";
        assertThrows(IllegalStateException.class,claim::beforeReset);
        assertEquals(List.of(FreshEducationTestDatabase.CLAIM_SQL),fake.writes);
    }
    @Test void noExtensionClaimMeansNoMutationOrDefaultConnection(){
        var source=mock(javax.sql.DataSource.class);var guarded=new FreshEducationTestDatabase.GuardedTemplate(source);
        assertThrows(IllegalStateException.class,()->guarded.update("DELETE FROM ai_monitor_family"));
        assertThrows(IllegalStateException.class,()->guarded.execute("TRUNCATE TABLE ai_device"));
        assertThrows(IllegalStateException.class,()->guarded.batchUpdate("DELETE FROM ai_agent"));
        verifyNoInteractions(source);
        assertThrows(IllegalStateException.class,FreshEducationTestDatabase::currentTemplate);
    }
    @Test void publicUrlValidationRejectsOldSchemasWithoutConfigurationOrConnections(){
        for(String url:List.of("jdbc:mysql://127.0.0.1:23306/xiaozhi_edu_test_20261029?",
                "jdbc:mysql://127.0.0.1:23306/xiaozhi_edu_journey_test_20261116?",
                "jdbc:mysql://127.0.0.1:23306/xiaozhi_esp32_local?"))
            assertThrows(IllegalArgumentException.class,()->FreshEducationTestDatabase.requireFreshUrl(url));
        assertThrows(IllegalArgumentException.class,()->FreshEducationTestDatabase.requireFreshUrl(null));
        assertDoesNotThrow(()->FreshEducationTestDatabase.requireFreshUrl(env().get("EDU_TEST_JDBC_URL")));
    }
}
