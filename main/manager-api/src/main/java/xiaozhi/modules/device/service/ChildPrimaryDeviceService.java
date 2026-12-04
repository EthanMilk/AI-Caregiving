package xiaozhi.modules.device.service;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.redis.RedisKeys;
import xiaozhi.common.redis.RedisUtils;

/** Child/agent identity survives hardware replacement. New hardware must prove
 * its approved enrollment credential before an atomic primary-device switch. */
@Service
public class ChildPrimaryDeviceService {
    private final JdbcTemplate db;
    private final RedisUtils cache;
    public ChildPrimaryDeviceService(JdbcTemplate db, RedisUtils cache) { this.db=db;this.cache=cache; }
    private Map<String,Object> one(String sql,Object... args) {
        var rows=db.queryForList(sql,args);return rows.isEmpty()?null:rows.getFirst();
    }
    private static String str(Object value) { return value==null?null:value.toString(); }
    private static long number(Object value) { return ((Number)value).longValue(); }
    private static String mac(String value) { return DeviceDiagnosticsService.mac(value); }
    public static String normalizeMac(String value) { return mac(value); }
    private void owner(Long user,String agent,boolean lock) {
        if(user==null || one("SELECT id FROM ai_agent WHERE id=? AND user_id=?"+(lock?" FOR UPDATE":""),agent,user)==null)
            throw new RenException("智能体不存在或无权访问");
    }
    private Map<String,Object> child(String agent,boolean lock) {
        return one("SELECT id,agent_id FROM ai_monitor_child WHERE BINARY agent_id=BINARY ? AND state<>'DELETED'"+(lock?" FOR UPDATE":""),agent);
    }
    private Map<String,Object> primary(String child,boolean lock) {
        var row=one("SELECT * FROM ai_child_primary_device WHERE child_id=?"+(lock?" FOR UPDATE":""),child);
        if(row==null)throw new RenException("儿童主设备配置缺失，请联系管理员");return row;
    }
    private void expire(String child) {
        db.update("UPDATE ai_child_device_transfer SET state='EXPIRED' WHERE child_id=? AND state='PENDING' AND expires_at<=CURRENT_TIMESTAMP(3)",child);
    }
    @Transactional
    public void attachChild(Long user,String childId,String agent) {
        owner(user,agent,true);
        var devices=db.queryForList("SELECT mac_address FROM ai_device WHERE BINARY agent_id=BINARY ? ORDER BY id FOR UPDATE",agent);
        if(devices.size()>1)throw new RenException("该智能体已有多台设备，请选择独立智能体；现有设备和记录不会删除");
        db.update("INSERT INTO ai_child_primary_device(child_id,agent_id,device_mac) VALUES(?,?,?)",childId,agent,
            devices.isEmpty()?null:mac(str(devices.getFirst().get("mac_address"))));
    }
    /** Manual/legacy claims cannot bypass physical enrollment for children. */
    public void guardLegacyBind(Long user,String agent) {
        owner(user,agent,true);
        if(child(agent,true)!=null)throw new RenException("儿童主设备请使用设备六位码绑定；更换设备请使用换机迁移");
    }
    @Transactional
    public String prepare(Long user,String agent,String address,String client,String pub,
            boolean replacement,String expectedMac,Long expectedGeneration,String pairingCode) {
        owner(user,agent,true);var child=child(agent,true);
        if(child==null) {
            if(replacement)throw new RenException("换机迁移仅适用于儿童专属智能体");
            return null;
        }
        String id=str(child.get("id")),target=mac(address);
        var current=primary(id,true);String old=str(current.get("device_mac"));long generation=number(current.get("generation"));
        if(replacement) {
            if(expectedMac==null || expectedGeneration==null)throw new RenException("请刷新并确认当前主设备后再换机");
            expectedMac=mac(expectedMac);
        }
        if(pairingCode==null || !pairingCode.matches("[0-9]{6}"))throw new RenException("设备配对会话无效，请重新获取验证码");
        // A fresh physical code is a new approval session, even when hardware,
        // public key and primary generation match an earlier expired request.
        String request=DeviceAuthService.sha256(id+"\n"+target+"\n"+client+"\n"+pub+"\n"+(replacement?expectedMac:old)+"\n"+(replacement?expectedGeneration:generation)+"\n"+pairingCode);
        var previous=one("SELECT * FROM ai_child_device_transfer WHERE id=?",request);
        if(previous!=null && "COMPLETED".equals(previous.get("state")) && target.equals(old))return request;
        if(replacement) {
            if(expectedMac==null || expectedGeneration==null || !Objects.equals(old,mac(expectedMac)) || generation!=expectedGeneration)
                throw new RenException("主设备已变化，请刷新后重新确认换机");
            if(target.equals(old))throw new RenException("新设备与当前主设备相同，无需换机");
        } else if(old!=null) {
            if(target.equals(old))return null; // Owner-approved recovery on the existing hardware.
            throw new RenException("该孩子已有主设备，请使用换机迁移；原设备和成长记录不会删除");
        }
        expire(id);
        var pending=one("SELECT * FROM ai_child_device_transfer WHERE child_id=? AND state='PENDING'",id);
        if(pending!=null) {
            if(request.equals(pending.get("id")))return request;
            throw new RenException("已有设备正在等待验证，请先完成或取消该次换机");
        }
        db.update("INSERT INTO ai_child_device_transfer(id,child_id,agent_id,old_mac,new_mac,expected_generation,client_id,public_key,state,actor_id,expires_at) VALUES(?,?,?,?,?,?,?,?,'PENDING',?,?)",
            request,id,agent,old,target,generation,client,pub,user,Timestamp.from(Instant.now().plusSeconds(600)));
        return request;
    }
    public void approve(String request,String revision) {
        if(request!=null) db.update("UPDATE ai_child_device_transfer SET credential_revision=? WHERE id=? AND state='PENDING'",revision,request);
    }
    private Map<String,Object> device(String address) {
        return one("SELECT d.agent_id,c.id AS child_id,p.device_mac AS primary_mac FROM ai_device d LEFT JOIN ai_monitor_child c ON BINARY c.agent_id=BINARY d.agent_id AND c.state<>'DELETED' LEFT JOIN ai_child_primary_device p ON BINARY p.child_id=BINARY c.id WHERE d.mac_identity=?",
            mac(address).replace(":",""));
    }
    public boolean isActive(String address) {
        var row=device(address);
        return row!=null && (row.get("child_id")==null || mac(address).equals(row.get("primary_mac")));
    }
    public void requireActive(String address) {
        if(!isActive(address))throw new RenException("设备不是该孩子当前主设备，无法访问儿童资料；请在智控台办理绑定或换机");
    }
    public boolean mayAuthenticate(String address,String client,String purpose) {
        if(isActive(address))return true;
        return "ota".equals(purpose) && one("SELECT id FROM ai_child_device_transfer WHERE new_mac=? AND client_id=? AND state='PENDING' AND expires_at>CURRENT_TIMESTAMP(3)",mac(address),client)!=null;
    }
    public boolean mayDeliver(String address,String client,String pub) {
        if(isActive(address))return true;
        return one("SELECT id FROM ai_child_device_transfer WHERE new_mac=? AND client_id=? AND BINARY public_key=BINARY ? AND state='PENDING' AND expires_at>CURRENT_TIMESTAMP(3)",mac(address),client,pub)!=null;
    }
    /** Null means no switch; empty means first activation; otherwise retired MAC. */
    @Transactional
    public String confirm(String address,String client,String pub,String revision) {
        String target=mac(address);var device=device(target);
        if(device==null)throw new RenException("设备不存在");
        if(device.get("child_id")==null)return null;
        String childId=str(device.get("child_id"));
        var current=primary(childId,true);
        var request=one("SELECT * FROM ai_child_device_transfer WHERE child_id=? AND new_mac=? AND client_id=? AND BINARY public_key=BINARY ? AND state='PENDING' AND expires_at>CURRENT_TIMESTAMP(3) FOR UPDATE",childId,target,client,pub);
        if(request==null) {
            if(target.equals(current.get("device_mac")))return null;
            throw new RenException("该次换机未获确认或已过期");
        }
        if(!Objects.equals(revision,request.get("credential_revision")) ||
            number(current.get("generation"))!=number(request.get("expected_generation")) ||
            !Objects.equals(current.get("device_mac"),request.get("old_mac")))
            throw new RenException("该次换机已失效，请重新提交设备验证码");
        String old=str(current.get("device_mac"));
        db.update("UPDATE ai_child_primary_device SET device_mac=?,generation=generation+1,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=?",target,childId);
        db.update("UPDATE ai_child_device_transfer SET state='COMPLETED',completed_at=CURRENT_TIMESTAMP(3) WHERE id=?",request.get("id"));
        cache.delete(RedisKeys.getAgentDeviceCountById(str(device.get("agent_id"))));
        return old==null?"":old;
    }
    @Transactional
    public void cancel(Long user,String agent,String request,Long generation) {
        owner(user,agent,true);var child=child(agent,true);
        if(child==null)throw new RenException("没有待确认的儿童换机");
        String id=str(child.get("id"));var current=primary(id,true);
        if(generation==null || generation!=number(current.get("generation")))throw new RenException("主设备状态已变化，请刷新");
        if(db.update("UPDATE ai_child_device_transfer SET state='CANCELLED' WHERE id=? AND child_id=? AND state='PENDING'",request,id)!=1)
            throw new RenException("换机已完成、已取消或已过期，请刷新状态");
        db.update("UPDATE ai_child_primary_device SET generation=generation+1,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=?",id);
    }
    @Transactional
    public boolean release(Long user,String agent,String address) {
        owner(user,agent,true);var child=child(agent,true);if(child==null)return false;
        String id=str(child.get("id")),target=mac(address);var current=primary(id,true);
        db.update("UPDATE ai_child_device_transfer SET state='CANCELLED' WHERE child_id=? AND state='PENDING' AND (new_mac=? OR old_mac=?)",id,target,target);
        if(target.equals(current.get("device_mac"))) {
            db.update("UPDATE ai_child_primary_device SET device_mac=NULL,generation=generation+1,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=?",id);
            db.update("INSERT INTO ai_child_device_transfer(id,child_id,agent_id,old_mac,new_mac,expected_generation,client_id,public_key,state,actor_id,expires_at,completed_at) VALUES(?,?,?,?,NULL,?,'','', 'UNBOUND',?,CURRENT_TIMESTAMP(3),CURRENT_TIMESTAMP(3))",
                UUID.randomUUID().toString().replace("-",""),id,agent,target,current.get("generation"),user);
        }
        cache.delete(RedisKeys.getAgentDeviceCountById(agent));return true;
    }
    public Map<String,Object> context(Long user,String agent) {
        owner(user,agent,false);var child=child(agent,false);
        if(child==null)return Map.of("childLinked",false);
        var current=primary(str(child.get("id")),false);var result=new LinkedHashMap<String,Object>();
        result.put("childLinked",true);result.put("childId",child.get("id"));result.put("primaryMac",current.get("device_mac"));result.put("generation",current.get("generation"));
        var pending=one("SELECT id,new_mac,expires_at FROM ai_child_device_transfer WHERE child_id=? AND state='PENDING' AND expires_at>CURRENT_TIMESTAMP(3)",child.get("id"));
        if(pending!=null)result.put("pending",pending);return result;
    }
    public String bindingState(String address) {
        var row=device(address);if(row==null || row.get("child_id")==null)return "GENERAL";
        if(mac(address).equals(row.get("primary_mac")))return "PRIMARY";
        return one("SELECT id FROM ai_child_device_transfer WHERE new_mac=? AND state='PENDING' AND expires_at>CURRENT_TIMESTAMP(3)",mac(address))!=null?"PENDING":"HISTORICAL";
    }
}
