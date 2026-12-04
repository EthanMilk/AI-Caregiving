package xiaozhi.modules.model.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.junit.jupiter.api.Assumptions.assumeTrue;
import static org.mockito.Mockito.mock;
import java.sql.Connection;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.apache.ibatis.mapping.Environment;
import org.apache.ibatis.logging.nologging.NoLoggingImpl;
import org.apache.ibatis.session.SqlSession;
import org.apache.ibatis.session.SqlSessionFactory;
import org.apache.ibatis.transaction.jdbc.JdbcTransactionFactory;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.extension.ExtendWith;
import xiaozhi.support.FreshEducationTestDatabase;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.MybatisSqlSessionFactoryBuilder;
import cn.hutool.json.JSONObject;
import xiaozhi.common.redis.RedisKeys;
import xiaozhi.modules.agent.dao.AgentDao;
import xiaozhi.modules.knowledge.dao.KnowledgeBaseDao;
import xiaozhi.modules.model.dao.ModelConfigDao;
import xiaozhi.modules.model.dao.ModelProviderDao;
import xiaozhi.modules.model.dto.ModelConfigBodyDTO;
import xiaozhi.support.IsolatedRedisFixture;

/** Real MyBatis persistence, without booting the dev application or connecting to its Redis. */
@ExtendWith(FreshEducationTestDatabase.class)
class ModelConfigPersistenceTest {
    static javax.sql.DataSource source;
    static SqlSessionFactory factory;
    static IsolatedRedisFixture cache;
    static final List<String> ownedTables=new ArrayList<>();
    SqlSession session;
    ModelConfigDao mapper;
    ModelConfigServiceImpl service;

    static void requireTestDatabase(String url){FreshEducationTestDatabase.requireFreshUrl(url);}
    static void verifyCatalog(Connection connection)throws Exception{FreshEducationTestDatabase.verifyCurrentPlanConnection(connection);}
    @BeforeAll static void initialize()throws Exception{
        String url=System.getenv("EDU_TEST_JDBC_URL");
        assumeTrue(url!=null&&System.getenv("XIAOZHI_TEST_REDIS_PORT")!=null,"explicit isolated JDBC and Redis fixtures required");
        requireTestDatabase(url);
        cache=IsolatedRedisFixture.open();
        source=FreshEducationTestDatabase.currentPlanDataSource();
        try{
            try(var connection=source.getConnection()){
                verifyCatalog(connection);
                // Never overwrite pre-existing tables, even inside a test schema.
                for(String table:List.of("ai_model_provider","ai_model_config")){
                    try(var found=connection.getMetaData().getTables(FreshEducationTestDatabase.namespaceForCurrentPlan(),null,table,new String[]{"TABLE"})){
                        if(found.next())throw new IllegalStateException("Unowned test table already exists: "+table);
                    }
                }
                create(connection,"ai_model_provider","id VARCHAR(32) PRIMARY KEY,model_type VARCHAR(32),provider_code VARCHAR(128),name VARCHAR(200),fields TEXT,sort INT,creator BIGINT,create_date DATETIME,updater BIGINT,update_date DATETIME");
                create(connection,"ai_model_config","id VARCHAR(32) PRIMARY KEY,model_type VARCHAR(32),model_code VARCHAR(128),model_name VARCHAR(200),is_default INT,is_enabled INT,config_json JSON,doc_link VARCHAR(500),remark TEXT,sort INT,creator BIGINT,create_date DATETIME,updater BIGINT,update_date DATETIME");
            }
            var configuration=new MybatisConfiguration();
            configuration.setMapUnderscoreToCamelCase(true);configuration.setLogImpl(NoLoggingImpl.class);
            configuration.setEnvironment(new Environment("isolated-persistence",new JdbcTransactionFactory(),source));
            configuration.addMapper(ModelConfigDao.class);configuration.addMapper(ModelProviderDao.class);
            factory=new MybatisSqlSessionFactoryBuilder().build(configuration);
        }catch(Exception|Error failure){try{cleanup();}catch(Exception cleanup){failure.addSuppressed(cleanup);}throw failure;}
    }
    private static void create(Connection connection,String name,String columns)throws Exception{
        try(var statement=connection.createStatement()){
            statement.execute("CREATE TABLE `"+name+"` ("+columns+") CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci");
            ownedTables.add(name);
        }
    }
    @AfterAll static void cleanup()throws Exception{
        // Keep tables and their evidence in this consumed one-time namespace.
        // The JUnit root-store owner seals it after the whole test plan ends.
        if(cache!=null){cache.close();cache=null;}
    }
    @BeforeEach void openSession(){
        session=factory.openSession(false);mapper=session.getMapper(ModelConfigDao.class);
        var providers=new ModelProviderServiceImpl(session.getMapper(ModelProviderDao.class),mock(KnowledgeBaseDao.class));
        service=new ModelConfigServiceImpl(mapper,providers,cache.redis,mock(AgentDao.class));
    }
    @AfterEach void closeSession(){if(session!=null){session.rollback(true);session.close();}}

    @ParameterizedTest @CsvSource({"tts,TTS","memory,Memory","intent,Intent"})
    void preservesRegisteredTypeWhenAddingAndEditing(String requestedType,String registeredType)throws Exception{
        String id=UUID.randomUUID().toString().replace("-",""),providerCode="test-"+id;
        try(var insert=session.getConnection().prepareStatement("INSERT INTO ai_model_provider (id,model_type,provider_code,name,fields) VALUES (?,?,?,?,?)")){
            insert.setString(1,id);insert.setString(2,registeredType);insert.setString(3,providerCode);
            insert.setString(4,"Persistence fixture");insert.setString(5,"[]");insert.executeUpdate();
        }
        var body=new ModelConfigBodyDTO();body.setId(id);body.setModelCode(providerCode);body.setModelName("Persistence fixture");
        body.setIsDefault(0);body.setIsEnabled(1);body.setSort(1);body.setConfigJson(new JSONObject().set("type",providerCode));
        var added=service.add(requestedType,providerCode,body);
        assertEquals(registeredType,added.getModelType());assertEquals(registeredType,stored("model_type",id));
        session.clearCache();assertEquals(providerCode,mapper.selectById(id).getConfigJson().getStr("type"));
        String key=RedisKeys.getModelConfigById(id);
        try{
            cache.redis.set(key,"cached model");body.setModelName("Updated persistence fixture");
            var edited=service.edit(requestedType,providerCode,id,body);
            assertEquals(registeredType,edited.getModelType());assertEquals(registeredType,stored("model_type",id));
            assertEquals(body.getModelName(),stored("model_name",id));assertNull(cache.redis.get(key));
        }finally{cache.redis.delete(key);cache.redis.delete(RedisKeys.getModelNameById(id));}
    }
    String stored(String column,String id)throws Exception{
        if(!List.of("model_type","model_name").contains(column))throw new IllegalArgumentException("Unexpected test column");
        try(var query=session.getConnection().prepareStatement("SELECT "+column+" FROM ai_model_config WHERE id=?")){
            query.setString(1,id);try(var rows=query.executeQuery()){assertTrue(rows.next());return rows.getString(1);}
        }
    }
}
