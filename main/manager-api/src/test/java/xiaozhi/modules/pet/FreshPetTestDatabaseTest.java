package xiaozhi.modules.pet;

import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class FreshPetTestDatabaseTest {
    static final String SCHEMA="xiaozhi_pet_fresh_20261116_0123456789abcdef",TOKEN="1".repeat(64);
    static Map<String,String> env(){return new HashMap<>(Map.of("PET_TEST_JDBC_URL","jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?useUnicode=true&characterEncoding=UTF-8&serverTimezone=Asia/Shanghai&allowPublicKeyRetrieval=true&useSSL=false",
        "PET_TEST_NAMESPACE",SCHEMA,"PET_TEST_OWNER_TOKEN",TOKEN,"EDU_TEST_JDBC_USER","petfix_0123456789abcdef","EDU_TEST_JDBC_PASSWORD","synthetic-only"));}
    static class FakeDatabase {
        String actual=SCHEMA,state="AVAILABLE",owner="",hash=FreshPetTestDatabase.sha(TOKEN);long rows;
        String actualUser="petfix_0123456789abcdef@localhost";
        Integer partialRevokes=0;
        List<String> tables=new ArrayList<>(FreshPetTestDatabase.REQUIRED_TABLES);
        Map<String,List<String>> columns=new HashMap<>();
        {FreshPetTestDatabase.REQUIRED_COLUMNS.forEach((key,value)->columns.put(key,new ArrayList<>(value)));}
        List<String> grants=List.of("GRANT USAGE ON *.* TO 'petfix_0123456789abcdef'@'localhost'","GRANT ALL PRIVILEGES ON `"+SCHEMA.replace("_","\\_")+"`.* TO 'petfix_0123456789abcdef'@'localhost'");
        boolean loseCas;List<String> writes=new ArrayList<>();int selectedDatabase;
        JdbcTemplate db=mock(JdbcTemplate.class,invocation->{
            String method=invocation.getMethod().getName();Object[] args=invocation.getArguments();
            String sql=args.length>0&&args[0] instanceof String text?text:"";
            if(method.equals("queryForObject")){
                if(sql.equals("SELECT DATABASE()")){selectedDatabase++;return actual;}
                if(sql.equals("SELECT CURRENT_USER()"))return actualUser;
                if(sql.equals("SELECT @@GLOBAL.partial_revokes"))return partialRevokes;
                if(sql.startsWith("SELECT COUNT(*)"))return rows;
            }
            if(method.equals("queryForList")){
                if(sql.equals("SHOW GRANTS"))return grants;
                if(sql.equals(FreshPetTestDatabase.TABLES_SELECT))return tables;
                if(sql.equals(FreshPetTestDatabase.COLUMNS_SELECT))return columns.get(args[3].toString());
                if(sql.equals(FreshPetTestDatabase.OWNER_SELECT))return List.of(Map.of("namespace",SCHEMA,"token_sha256",hash,"state",state,"owner_jvm",owner));
            }
            if(method.equals("update")){
                writes.add(sql);
                if(sql.equals(FreshPetTestDatabase.CLAIM_SQL)){
                    if(loseCas||!state.equals("AVAILABLE"))return 0;
                    state="CLAIMED";owner=(String)args[1];return 1;
                }
                if(sql.equals(FreshPetTestDatabase.CONSUME_SQL)){state="CONSUMED";return 1;}
            }
            return RETURNS_DEFAULTS.answer(invocation);
        });
    }
    @Test void absentConfigurationRejectsBeforeConnecting(){
        AtomicInteger connects=new AtomicInteger();
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquireConfigured(Map.of(),c->{connects.incrementAndGet();throw new AssertionError();},"jvm"));
        assertEquals(0,connects.get());
    }
    @Test void everyOldFixedNamespaceAndUnsafeUrlRejectsBeforeConnecting(){
        var invalid=List.of(
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_pet_completion_test_20261116",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_pet_acceptance_fix_20261116_1329",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_pet_test_20261029",
            "jdbc:mysql://127.0.0.1:23306/xiaozhi_esp32_local",
            "jdbc:mysql://localhost:23306/"+SCHEMA,
            "jdbc:mysql://127.0.0.1:3306/"+SCHEMA,
            "jdbc:mysql://synthetic:secret@127.0.0.1:23306/"+SCHEMA,
            "jdbc:mysql://127.0.0.1:23306/%78iaozhi_pet_fresh_20261116_0123456789abcdef",
            "jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?allowMultiQueries=true",
            "jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?sessionVariables=sql_mode=0",
            "jdbc:mysql://127.0.0.1:23306/"+SCHEMA+"?useSSL=false&useSSL=false");
        for(String url:invalid){var env=env();env.put("PET_TEST_JDBC_URL",url);AtomicInteger connects=new AtomicInteger();
            assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquireConfigured(env,c->{connects.incrementAndGet();throw new AssertionError();},"jvm"));
            assertEquals(0,connects.get());}
    }
    @Test void missingOwnerTokenAndNamespaceDoNotConnect(){
        for(String key:List.of("PET_TEST_OWNER_TOKEN","PET_TEST_NAMESPACE","EDU_TEST_JDBC_USER","EDU_TEST_JDBC_PASSWORD")){
            var env=env();env.remove(key);AtomicInteger connects=new AtomicInteger();
            assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquireConfigured(env,c->{connects.incrementAndGet();throw new AssertionError();},"jvm"));
            assertEquals(0,connects.get());
        }
    }
    @Test void actualDatabaseMismatchRejectsWithoutMutation(){
        FakeDatabase fake=new FakeDatabase();fake.actual="xiaozhi_esp32_local";
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
        assertEquals(1,fake.selectedDatabase);assertTrue(fake.writes.isEmpty());
    }
    @Test void sharedCredentialsAndCrossSchemaPrivilegesCannotReachCleanup(){
        var shared=env();shared.put("EDU_TEST_JDBC_USER","xiaozhi_local");
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.Config.from(shared));
        for(boolean differentUser:List.of(false,true)){
            FakeDatabase fake=new FakeDatabase();
            if(differentUser)fake.actualUser="xiaozhi_local@localhost";
            else fake.grants=List.of("GRANT ALL PRIVILEGES ON *.* TO 'petfix_0123456789abcdef'@'localhost'");
            assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
            assertTrue(fake.writes.isEmpty());
        }
    }
    @Test void oldRowsOrIncorrectClaimTokenNeverPermitCleanup(){
        for(boolean wrongToken:List.of(false,true)){
            FakeDatabase fake=new FakeDatabase();if(wrongToken)fake.hash="f".repeat(64);else fake.rows=1;
            assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
            assertTrue(fake.writes.isEmpty());
        }
    }
    @Test void missingRuntimeTableRejectsBeforeClaimOrFixtureCleanup(){
        FakeDatabase fake=new FakeDatabase();fake.tables.remove("ai_monitor_session");
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
        assertTrue(fake.writes.isEmpty());assertEquals("AVAILABLE",fake.state);
    }
    @Test void missingRuntimeColumnsRejectBeforeClaimOrFixtureCleanup(){
        for(String table:FreshPetTestDatabase.REQUIRED_COLUMNS.keySet()){
            FakeDatabase fake=new FakeDatabase();fake.columns.get(table).clear();
            assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
            assertTrue(fake.writes.isEmpty());assertEquals("AVAILABLE",fake.state);
        }
    }
    @Test void wildcardDatabasePatternIsRejectedWhenPartialRevokesIsOff(){
        FakeDatabase fake=new FakeDatabase();
        fake.grants=List.of("GRANT ALL PRIVILEGES ON `"+SCHEMA+"`.* TO 'petfix_0123456789abcdef'@'localhost'");
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
        assertTrue(fake.writes.isEmpty());
    }
    @Test void partialRevokesOnUsesTheActualLiteralDatabaseName(){
        FakeDatabase fake=new FakeDatabase();fake.partialRevokes=1;
        fake.grants=List.of("GRANT ALL PRIVILEGES ON `"+SCHEMA+"`.* TO `petfix_0123456789abcdef`@`localhost`");
        var claim=FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm");
        claim.close();assertEquals("CONSUMED",fake.state);
    }
    @Test void missingGrantInterpretationOrUnreviewedGrantsNeverPermitCleanup(){
        for(int sample=0;sample<7;sample++){
            FakeDatabase fake=new FakeDatabase();
            if(sample==0)fake.partialRevokes=null;
            if(sample==1)fake.partialRevokes=2;
            if(sample==2)fake.grants=List.of("GRANT USAGE ON *.* TO 'petfix_0123456789abcdef'@'localhost'");
            if(sample==3)fake.grants=List.of("GRANT ALL PRIVILEGES ON `"+SCHEMA.replace("_","\\_")+"`.* TO 'petfix_0123456789abcdef'@'localhost' WITH GRANT OPTION");
            if(sample==4)fake.grants=List.of("GRANT `some_role`@`localhost` TO `petfix_0123456789abcdef`@`localhost`");
            if(sample==5){fake.partialRevokes=1;}
            if(sample==6)fake.grants=List.of("GRANT ALL PRIVILEGES ON `"+SCHEMA.replace("_","\\_")+"`.* TO 'other_user'@'localhost'");
            assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
            assertTrue(fake.writes.isEmpty());
        }
    }
    @Test void atomicCasLoserNeverGetsAClaim(){
        FakeDatabase fake=new FakeDatabase();fake.loseCas=true;
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm"));
        assertEquals(List.of(FreshPetTestDatabase.CLAIM_SQL),fake.writes);
    }
    @Test void aSecondJvmAndLaterRerunCannotReuseTheNamespace(){
        FakeDatabase fake=new FakeDatabase();var config=FreshPetTestDatabase.Config.from(env());
        var first=FreshPetTestDatabase.acquire(config,fake.db,"jvm-one");
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(config,fake.db,"jvm-two"));
        first.beforeReset();first.close();assertEquals("CONSUMED",fake.state);
        assertThrows(IllegalStateException.class,first::beforeReset);
        assertThrows(IllegalStateException.class,()->FreshPetTestDatabase.acquire(config,fake.db,"jvm-one"));
        assertEquals(List.of(FreshPetTestDatabase.CLAIM_SQL,FreshPetTestDatabase.CONSUME_SQL),fake.writes);
    }
    @Test void cleanupRechecksActualDatabaseAndCurrentOwner(){
        FakeDatabase fake=new FakeDatabase();var claim=FreshPetTestDatabase.acquire(FreshPetTestDatabase.Config.from(env()),fake.db,"jvm");
        fake.actual="xiaozhi_pet_completion_test_20261116";
        assertThrows(IllegalStateException.class,claim::beforeReset);
        fake.actual=SCHEMA;fake.owner="other-jvm";
        assertThrows(IllegalStateException.class,claim::beforeReset);
        assertEquals(List.of(FreshPetTestDatabase.CLAIM_SQL),fake.writes);
    }
    @Test void noExtensionClaimMeansNoMutationOrDefaultConnection(){
        var source=mock(javax.sql.DataSource.class);var guarded=new FreshPetTestDatabase.GuardedTemplate(source);
        assertThrows(IllegalStateException.class,()->guarded.update("DELETE FROM ai_monitor_family"));
        assertThrows(IllegalStateException.class,()->guarded.execute("TRUNCATE TABLE ai_device"));
        assertThrows(IllegalStateException.class,()->guarded.batchUpdate("DELETE FROM ai_agent"));
        verifyNoInteractions(source);
        assertThrows(IllegalStateException.class,FreshPetTestDatabase::currentTemplate);
    }
}
