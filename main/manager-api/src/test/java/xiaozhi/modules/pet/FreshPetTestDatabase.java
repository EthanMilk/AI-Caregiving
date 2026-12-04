package xiaozhi.modules.pet;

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
public final class FreshPetTestDatabase implements BeforeEachCallback, AfterEachCallback {
    static final String OWNER_TABLE="codex_pet_test_namespace_owner";
    static final Set<String> REQUIRED_TABLES=Set.of(
        OWNER_TABLE,"ai_agent","ai_child_age_stage","ai_child_primary_device","ai_device",
        "ai_edu_answer","ai_edu_answer_history","ai_edu_book","ai_edu_bookmark","ai_edu_course",
        "ai_edu_daily_task","ai_edu_event","ai_edu_offline_pack","ai_edu_offline_view","ai_edu_plan",
        "ai_edu_profile","ai_edu_review","ai_edu_review_attempt","ai_edu_run","ai_edu_teaching_event",
        "ai_monitor_alert","ai_monitor_attention","ai_monitor_attention_signal","ai_monitor_audit","ai_monitor_child",
        "ai_monitor_consent","ai_monitor_delivery","ai_monitor_event","ai_monitor_family","ai_monitor_feedback",
        "ai_monitor_invite","ai_monitor_member","ai_monitor_notification","ai_monitor_plan","ai_monitor_plan_activity",
        "ai_monitor_plan_progress","ai_monitor_report","ai_monitor_review","ai_monitor_session","ai_pet_challenge",
        "ai_pet_feed","ai_pet_followup","ai_pet_food","ai_pet_growth_memory","ai_pet_profile",
        "ai_pet_reminder","ai_pet_reminder_delivery","ai_pet_reward","ai_pet_usage");
    static final Map<String,Set<String>> REQUIRED_COLUMNS=Map.of(
        "ai_monitor_child",Set.of("id","family_id","sharing_version","policy_version","cloud_consent","share_evidence"),
        "ai_monitor_session",Set.of("id","child_id","device_mac","external_id","assent","notice_at","notice_version","age_stage","sharing_notice_version","created_at","updated_at"),
        "ai_monitor_event",Set.of("id","child_id","session_id","role","content","correction","excluded","policy_version","source","created_at"),
        "ai_monitor_consent",Set.of("id","child_id","actor_id","action","scope_json","policy_version","created_at"),
        "ai_monitor_plan",Set.of("spec_json","revision","source_session_id","source_revision","source_evidence_json","source_review_id","review_day"));
    static final String OWNER_SELECT="SELECT namespace,token_sha256,state,owner_jvm FROM "+OWNER_TABLE+" WHERE namespace=?";
    static final String TABLES_SELECT="SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=? AND TABLE_TYPE='BASE TABLE'";
    static final String COLUMNS_SELECT="SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=? AND TABLE_NAME=?";
    static final String CLAIM_SQL="UPDATE "+OWNER_TABLE+" SET state='CLAIMED',owner_jvm=?,claimed_at=CURRENT_TIMESTAMP(6) WHERE namespace=? AND token_sha256=? AND state='AVAILABLE'";
    static final String CONSUME_SQL="UPDATE "+OWNER_TABLE+" SET state='CONSUMED',finished_at=CURRENT_TIMESTAMP(6) WHERE namespace=? AND owner_jvm=? AND state='CLAIMED'";
    private static final ExtensionContext.Namespace STORE=ExtensionContext.Namespace.create(FreshPetTestDatabase.class);
    private static final ThreadLocal<Claim> CURRENT=new ThreadLocal<>();

    static final class Config {
        final String url,schema,username,password,tokenHash;
        Config(String url,String schema,String username,String password,String tokenHash){
            this.url=url;this.schema=schema;this.username=username;this.password=password;this.tokenHash=tokenHash;
        }
        static Config from(Map<String,String> env){
            String url=env.get("PET_TEST_JDBC_URL"),token=env.get("PET_TEST_OWNER_TOKEN");
            String username=env.get("EDU_TEST_JDBC_USER"),password=env.get("EDU_TEST_JDBC_PASSWORD");
            if(url==null||token==null||!token.matches("[0-9a-f]{64}")||username==null||!username.matches("petfix_[0-9a-f]{16}")||password==null)
                throw new IllegalStateException("Explicit fresh namespace, credentials and one-time owner token are required");
            try{
                if(!url.startsWith("jdbc:mysql://"))throw new IllegalArgumentException();
                URI uri=URI.create(url.substring(5));String schema=uri.getRawPath().substring(1);
                if(!"127.0.0.1".equals(uri.getHost())||uri.getPort()!=23306||uri.getUserInfo()!=null||uri.getFragment()!=null
                    ||!schema.matches("xiaozhi_pet_fresh_[0-9]{8}_[0-9a-f]{16,32}")
                    ||!schema.equals(env.get("PET_TEST_NAMESPACE")))throw new IllegalArgumentException();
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
            }catch(RuntimeException error){throw new IllegalStateException("Only an explicit fresh local pet-test namespace is permitted");}
        }
        boolean same(Config other){return url.equals(other.url)&&schema.equals(other.schema)&&username.equals(other.username)
            &&password.equals(other.password)&&tokenHash.equals(other.tokenHash);}
        @Override public String toString(){return "FreshPetTestDatabase["+schema+", credentials redacted]";}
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
    static void permissionsMatch(JdbcTemplate db,Config config){
        Integer partialRevokes=db.queryForObject("SELECT @@GLOBAL.partial_revokes",Integer.class);
        if(partialRevokes==null||(partialRevokes!=0&&partialRevokes!=1))
            throw new IllegalStateException("Cannot determine literal database grant interpretation");
        String pattern=partialRevokes==0?config.schema.replace("_","\\_").replace("%","\\%"):config.schema;
        var grants=db.queryForList("SHOW GRANTS",String.class);
        if(grants.isEmpty())throw new IllegalStateException("Cannot verify namespace-only database permissions");
        boolean scoped=false;
        for(String grant:grants){
            boolean accepted=false;
            for(String host:List.of("localhost","127.0.0.1"))for(String quote:List.of("`","'")){
                String account=quote+config.username+quote+"@"+quote+host+quote;
                if(grant.equals("GRANT USAGE ON *.* TO "+account))accepted=true;
                if(grant.equals("GRANT ALL PRIVILEGES ON `"+pattern+"`.* TO "+account)){accepted=true;scoped=true;}
            }
            if(!accepted)throw new IllegalStateException("Test user has nonliteral or unreviewed privileges");
        }
        if(!scoped)throw new IllegalStateException("Missing literal namespace-only database grant");
    }
    static Claim acquire(Config config,JdbcTemplate db,String owner){
        databaseMatches(db,config);
        String actualUser=db.queryForObject("SELECT CURRENT_USER()",String.class);
        if(actualUser==null||!actualUser.startsWith(config.username+"@"))throw new IllegalStateException("Temporary database user does not match");
        permissionsMatch(db,config);
        var row=ownerRow(db,config);
        if(!"AVAILABLE".equals(row.get("state"))||!Objects.toString(row.get("owner_jvm"),"").isBlank())
            throw new IllegalStateException("Namespace already claimed or consumed; create a new one");
        var tables=db.queryForList(TABLES_SELECT,String.class,config.schema);
        if(!tables.containsAll(REQUIRED_TABLES))
            throw new IllegalStateException("Fresh namespace is not fully prepared");
        for(var required:REQUIRED_COLUMNS.entrySet()){
            var columns=db.queryForList(COLUMNS_SELECT,String.class,config.schema,required.getKey());
            if(!columns.containsAll(required.getValue()))throw new IllegalStateException("Fresh namespace is missing runtime columns");
        }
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
    @Override public void beforeEach(ExtensionContext context){
        var env=System.getenv();Assumptions.assumeTrue(env.containsKey("PET_TEST_JDBC_URL"),"No fresh pet-test namespace configured; no database connection opened");
        Config config=Config.from(env);
        Claim claim=context.getRoot().getStore(STORE).getOrComputeIfAbsent("claim",key->
            acquireConfigured(env,c->new GuardedTemplate(new DriverManagerDataSource(c.url,c.username,c.password)),
                ProcessHandle.current().pid()+"-"+UUID.randomUUID()),Claim.class);
        if(!claim.config.same(config))throw new IllegalStateException("Namespace configuration changed during a test plan");
        claim.beforeReset();CURRENT.set(claim);
    }
    @Override public void afterEach(ExtensionContext context){CURRENT.remove();}
    static JdbcTemplate currentTemplate(){
        Claim claim=CURRENT.get();if(claim==null)throw new IllegalStateException("Fresh-namespace extension is required before setup");
        claim.beforeReset();return claim.db;
    }
    static void beforeDestructiveSetup(JdbcTemplate db){
        Claim claim=CURRENT.get();if(claim==null||claim.db!=db)throw new IllegalStateException("Unowned database template");
        claim.beforeReset();
    }
}
