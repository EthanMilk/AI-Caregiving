package xiaozhi.support;

import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.util.function.Function;
import javax.sql.DataSource;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.extension.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

/** One fresh namespace per JUnit test plan. Never authorizes a fixed old DB. */
public final class FreshEducationTestDatabase implements BeforeAllCallback, BeforeEachCallback, AfterEachCallback {
    static final String OWNER_TABLE="codex_edu_test_namespace_owner";
    static final String OWNER_SELECT="SELECT namespace,token_sha256,state,owner_jvm FROM "+OWNER_TABLE+" WHERE namespace=?";
    static final String TABLES_SELECT="SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=? AND TABLE_TYPE='BASE TABLE'";
    static final String CLAIM_SQL="UPDATE "+OWNER_TABLE+" SET state='CLAIMED',owner_jvm=?,claimed_at=CURRENT_TIMESTAMP(6) WHERE namespace=? AND token_sha256=? AND state='AVAILABLE'";
    static final String CONSUME_SQL="UPDATE "+OWNER_TABLE+" SET state='CONSUMED',finished_at=CURRENT_TIMESTAMP(6) WHERE namespace=? AND owner_jvm=? AND state='CLAIMED'";
    private static final ExtensionContext.Namespace STORE=ExtensionContext.Namespace.create(FreshEducationTestDatabase.class);
    private static final ThreadLocal<Claim> CURRENT=new ThreadLocal<>();
    private static volatile Claim PLAN;

    static final class Config {
        final String url,schema,username,password,tokenHash;
        Config(String url,String schema,String username,String password,String tokenHash){
            this.url=url;this.schema=schema;this.username=username;this.password=password;this.tokenHash=tokenHash;
        }
        static Config from(Map<String,String> env){
            String url=env.get("EDU_TEST_JDBC_URL"),token=env.get("EDU_TEST_OWNER_TOKEN");
            String username=env.get("EDU_TEST_JDBC_USER"),password=env.get("EDU_TEST_JDBC_PASSWORD");
            if(url==null||token==null||!token.matches("[0-9a-f]{64}")||username==null||!username.matches("edufix_[0-9a-f]{16}")||password==null)
                throw new IllegalStateException("Explicit fresh namespace, credentials and one-time owner token are required");
            try{
                if(!url.startsWith("jdbc:mysql://"))throw new IllegalArgumentException();
                URI uri=URI.create(url.substring(5));String schema=uri.getRawPath().substring(1);
                if(!"127.0.0.1".equals(uri.getHost())||uri.getPort()!=23306||uri.getUserInfo()!=null||uri.getFragment()!=null
                    ||!schema.matches("xiaozhiedufresh[0-9]{8}[0-9a-f]{32}")
                    ||!schema.equals(env.get("EDU_TEST_NAMESPACE")))throw new IllegalArgumentException();
                var allowed=Map.of("useUnicode","true","characterEncoding","UTF-8","serverTimezone","Asia/Shanghai",
                    "allowPublicKeyRetrieval","true","useSSL","false","allowMultiQueries","false",
                    "connectTimeout","5000","socketTimeout","10000");
                Set<String> seen=new HashSet<>();
                if(uri.getRawQuery()!=null)for(String item:uri.getRawQuery().split("&",-1)){
                    String[] parts=item.split("=",2);
                    if(parts.length!=2)throw new IllegalArgumentException();
                    String key=URLDecoder.decode(parts[0],StandardCharsets.UTF_8),value=URLDecoder.decode(parts[1],StandardCharsets.UTF_8);
                    if(!seen.add(key.toLowerCase(Locale.ROOT))||!value.equals(allowed.get(key)))throw new IllegalArgumentException();
                }
                return new Config(url,schema,username,password,sha(token));
            }catch(RuntimeException error){throw new IllegalStateException("Only an explicit fresh local education-test namespace is permitted");}
        }
        boolean same(Config other){return url.equals(other.url)&&schema.equals(other.schema)&&username.equals(other.username)
            &&password.equals(other.password)&&tokenHash.equals(other.tokenHash);}
        @Override public String toString(){return "FreshEducationTestDatabase["+schema+", credentials redacted]";}
    }

    static String sha(String value){
        try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));}
        catch(Exception error){throw new IllegalStateException("SHA-256 unavailable");}
    }
    static void databaseMatches(JdbcTemplate db,Config config){
        if(!config.schema.equals(db.queryForObject("SELECT DATABASE()",String.class)))
            throw new IllegalStateException("Actual database does not match the fresh namespace; no cleanup permitted");
    }
    static Map<String,Object> ownerRow(JdbcTemplate db,Config config){
        var rows=db.queryForList(OWNER_SELECT,config.schema);
        if(rows.size()!=1)throw new IllegalStateException("Missing or ambiguous one-time namespace owner");
        var row=rows.getFirst();
        if(!config.schema.equals(row.get("namespace"))||!MessageDigest.isEqual(config.tokenHash.getBytes(StandardCharsets.US_ASCII),
                Objects.toString(row.get("token_sha256"),"").getBytes(StandardCharsets.US_ASCII)))
            throw new IllegalStateException("Namespace owner token does not match");
        return row;
    }
    static Claim acquire(Config config,JdbcTemplate db,String owner){
        databaseMatches(db,config);
        String actualUser=db.queryForObject("SELECT CURRENT_USER()",String.class);
        if(actualUser==null||!actualUser.startsWith(config.username+"@"))throw new IllegalStateException("Temporary database user does not match");
        var grants=db.queryForList("SHOW GRANTS",String.class);
        if(grants.isEmpty())throw new IllegalStateException("Cannot verify namespace-only database permissions");
        for(String grant:grants){
            String upper=grant.toUpperCase(Locale.ROOT);
            if(upper.contains("WITH GRANT OPTION"))throw new IllegalStateException("Test user cannot delegate database permissions");
            if(upper.startsWith("GRANT USAGE ON *.* TO "))continue;
            if(!upper.contains(" ON `"+config.schema.toUpperCase(Locale.ROOT)+"`.* TO "))
                throw new IllegalStateException("Test user has privileges outside the fresh namespace");
        }
        var row=ownerRow(db,config);
        if(!"AVAILABLE".equals(row.get("state"))||!Objects.toString(row.get("owner_jvm"),"").isBlank())
            throw new IllegalStateException("Namespace already claimed or consumed; create a new one");
        var tables=db.queryForList(TABLES_SELECT,String.class,config.schema);
        if(!tables.containsAll(List.of(OWNER_TABLE,"ai_monitor_family","ai_device","ai_agent")))
            throw new IllegalStateException("Fresh namespace is not fully prepared");
        for(String table:tables){
            if(!table.matches("[a-zA-Z0-9_]+"))throw new IllegalStateException("Unexpected table identifier");
            if(OWNER_TABLE.equals(table))continue;
            Long count=db.queryForObject("SELECT COUNT(*) FROM `"+table+"`",Long.class);
            if(count==null||count!=0)throw new IllegalStateException("Existing application rows must be preserved; namespace is not fresh");
        }
        if(db.update(CLAIM_SQL,owner,config.schema,config.tokenHash)!=1)
            throw new IllegalStateException("Another JVM claimed this namespace; no cleanup permitted");
        Claim claim=new Claim(config,db,owner);
        if(db instanceof GuardedTemplate guarded)guarded.claim=claim;
        return claim;
    }
    static Claim acquireConfigured(Map<String,String> env,Function<Config,JdbcTemplate> connector,String owner){
        Config config=Config.from(env);return acquire(config,connector.apply(config),owner);
    }
    static final class Claim implements ExtensionContext.Store.CloseableResource {
        final Config config;final JdbcTemplate db;final String owner;boolean closed;
        Claim(Config config,JdbcTemplate db,String owner){this.config=config;this.db=db;this.owner=owner;}
        void beforeReset(){
            if(closed)throw new IllegalStateException("Test plan already finished; namespace cannot be reused");
            databaseMatches(db,config);var row=ownerRow(db,config);
            if(!"CLAIMED".equals(row.get("state"))||!owner.equals(row.get("owner_jvm")))
                throw new IllegalStateException("Active JVM does not own this namespace; no cleanup permitted");
        }
        @Override public void close(){
            if(closed)return;beforeReset();
            if(db.update(CONSUME_SQL,config.schema,owner)!=1)throw new IllegalStateException("Could not seal test namespace");
            closed=true;
        }
    }
    static final class GuardedTemplate extends JdbcTemplate {
        volatile Claim claim;
        GuardedTemplate(DataSource source){super(source);}
        void beforeMutation(String sql){
            if(CLAIM_SQL.equals(sql)&&claim==null)return;
            if(claim==null)throw new IllegalStateException("No one-time namespace owner; mutation refused");
            claim.beforeReset();
        }
        @Override public int update(String sql){beforeMutation(sql);return super.update(sql);}
        @Override public int update(String sql,Object... args){beforeMutation(sql);return super.update(sql,args);}
        @Override public int update(String sql,Object[] args,int[] types){beforeMutation(sql);return super.update(sql,args,types);}
        @Override public void execute(String sql){beforeMutation(sql);super.execute(sql);}
        @Override public int[] batchUpdate(String... sql){for(String item:sql)beforeMutation(item);return super.batchUpdate(sql);}
        @Override public int[] batchUpdate(String sql,List<Object[]> args){beforeMutation(sql);return super.batchUpdate(sql,args);}
        @Override public int[] batchUpdate(String sql,List<Object[]> args,int[] types){beforeMutation(sql);return super.batchUpdate(sql,args,types);}
    }
    private static Claim ownedPlan(ExtensionContext context){
        var env=System.getenv();Assumptions.assumeTrue(env.containsKey("EDU_TEST_JDBC_URL"),"No fresh education-test namespace configured; no database connection opened");
        Config config=Config.from(env);
        Claim claim=context.getRoot().getStore(STORE).getOrComputeIfAbsent("claim",key->
            acquireConfigured(env,c->new GuardedTemplate(new DriverManagerDataSource(c.url,c.username,c.password)),
                ProcessHandle.current().pid()+"-"+UUID.randomUUID()),Claim.class);
        if(!claim.config.same(config))throw new IllegalStateException("Namespace configuration changed during a test plan");
        claim.beforeReset();PLAN=claim;return claim;
    }
    @Override public void beforeAll(ExtensionContext context){ownedPlan(context);}
    @Override public void beforeEach(ExtensionContext context){CURRENT.set(ownedPlan(context));}
    @Override public void afterEach(ExtensionContext context){CURRENT.remove();}
    public static JdbcTemplate currentTemplate(){
        Claim claim=CURRENT.get();if(claim==null)throw new IllegalStateException("Fresh-namespace extension is required before setup");
        claim.beforeReset();return claim.db;
    }
    public static void beforeDestructiveSetup(JdbcTemplate db){
        Claim claim=CURRENT.get();if(claim==null||claim.db!=db)throw new IllegalStateException("Unowned database template");
        claim.beforeReset();
    }

    private static Claim activePlan(){
        Claim claim=PLAN;if(claim==null)throw new IllegalStateException("Fresh-namespace extension is required before class setup");
        claim.beforeReset();return claim;
    }
    public static DataSource currentPlanDataSource(){return activePlan().db.getDataSource();}
    public static String namespaceForCurrentPlan(){return activePlan().config.schema;}
    public static void verifyCurrentPlanConnection(java.sql.Connection connection)throws java.sql.SQLException{
        Claim claim=activePlan();
        try(var statement=connection.createStatement();var row=statement.executeQuery("SELECT DATABASE(),CURRENT_USER()")){
            if(!row.next()||!claim.config.schema.equals(row.getString(1))||!row.getString(2).startsWith(claim.config.username+"@"))
                throw new IllegalStateException("Connection does not belong to the one-time fresh namespace");
        }
    }
    /** Pure URL validation; synthetic credentials are never used to connect. */
    public static void requireFreshUrl(String url){
        try{
            if(url==null||!url.startsWith("jdbc:mysql://"))throw new IllegalArgumentException();
            String schema=URI.create(url.substring(5)).getRawPath().substring(1);
            Config.from(Map.of("EDU_TEST_JDBC_URL",url,"EDU_TEST_NAMESPACE",schema,
                "EDU_TEST_OWNER_TOKEN","0".repeat(64),"EDU_TEST_JDBC_USER","edufix_0000000000000000",
                "EDU_TEST_JDBC_PASSWORD","url-validation-only"));
        }catch(RuntimeException error){throw new IllegalArgumentException("An explicit fresh local education namespace is required");}
    }
}
