package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.LongSupplier;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;

/** Short-lived, owner-only snapshots. No image is retained, logged, or sent to a vision model. */
@Service
@RequiredArgsConstructor
public class CameraPreviewService {
    private final JdbcTemplate db;
    private final DeviceService devices;
    private final ObjectMapper json;
    private final Map<String,Lease> leases = new ConcurrentHashMap<>();
    private final Map<String,Capture> captures = new ConcurrentHashMap<>();
    private LongSupplier ticks=System::nanoTime;
    private LongSupplier wall=System::currentTimeMillis;
    private static final long TTL=120_000_000_000L,INTERVAL=1_000_000_000L;
    private static final class Capture {
        final AtomicBoolean busy=new AtomicBoolean();
        volatile long lastFrame;
        volatile boolean requested;
    }
    private static final class Lease {
        final String mac, child; final Long user; final long expires,born;
        final long permissionRevision, policyVersion;
        final Capture capture;
        Lease(String mac, Authorization auth, Long user, long expires,long born,Capture capture) {
            this.mac=mac; this.child=auth.child(); this.user=user; this.expires=expires;this.born=born;this.capture=capture;
            this.permissionRevision=auth.permissionRevision();this.policyVersion=auth.policyVersion();
        }
    }
    private record Authorization(String child,long permissionRevision,long policyVersion) {}
    private static long version(Object value){return value instanceof Number n?n.longValue():0;}
    private static boolean permitted(Map<String,Object> row){
        return Set.of("ACTIVE","EDUCATION_ONLY").contains(Objects.toString(row.get("state"),""))
            &&yes(row.get("camera_allowed"))&&yes(row.get("enabled"))
            &&row.get("revision") instanceof Number n&&n.longValue()>0;
    }
    private Authorization authorize(String mac) {
        Long user=SecurityUser.getUserId();
        if(user==null)throw new RenException("请先登录");
        var rows=db.queryForList("""
            SELECT c.id child_id,c.state,c.policy_version,p.camera_allowed,p.enabled,p.revision
            FROM ai_device d LEFT JOIN ai_monitor_child c ON BINARY c.agent_id=BINARY d.agent_id
            LEFT JOIN ai_pet_profile p ON p.child_id=c.id WHERE d.mac_address=? AND d.user_id=?
            """,mac,user);
        if(rows.size()!=1)throw new RenException("设备不存在或无权访问");
        var row=rows.getFirst();
        if(row.get("child_id")!=null && !permitted(row))
            throw new RenException("请先在宠物与家长设置中允许摄像头");
        return new Authorization(Objects.toString(row.get("child_id"),""),version(row.get("revision")),version(row.get("policy_version")));
    }
    private static boolean yes(Object value){return Boolean.TRUE.equals(value)||"1".equals(String.valueOf(value));}
    /** Also clears abandoned leases when the browser disappears without DELETE. */
    @org.springframework.scheduling.annotation.Scheduled(fixedDelay=30000)
    public synchronized void prune(){
        long tick=ticks.getAsLong();
        leases.entrySet().removeIf(e->tick-e.getValue().born>=TTL);
        captures.entrySet().removeIf(e->!e.getValue().busy.get()
            &&(!e.getValue().requested||tick-e.getValue().lastFrame>=INTERVAL)
            &&leases.values().stream().noneMatch(l->l.mac.equals(e.getKey())));
    }
    /** Called only by the signed standby endpoint. Recheck owner and camera policy without a web session. */
    public boolean waiting(String address){
        String mac=DeviceDiagnosticsService.mac(address);prune();
        var candidate=leases.entrySet().stream().filter(e->e.getValue().mac.equals(mac)).findFirst();
        if(candidate.isEmpty())return false;
        var entry=candidate.get();var l=entry.getValue();
        var rows=db.queryForList("SELECT d.user_id,c.id child_id,c.state,c.policy_version,p.camera_allowed,p.enabled,p.revision FROM ai_device d LEFT JOIN ai_monitor_child c ON BINARY c.agent_id=BINARY d.agent_id LEFT JOIN ai_pet_profile p ON p.child_id=c.id WHERE d.mac_address=?",mac);
        boolean allowed=rows.size()==1&&Objects.toString(rows.getFirst().get("user_id"),"").equals(l.user.toString())
            &&Objects.toString(rows.getFirst().get("child_id"),"").equals(l.child)
            &&version(rows.getFirst().get("revision"))==l.permissionRevision
            &&version(rows.getFirst().get("policy_version"))==l.policyVersion
            &&(l.child.isEmpty()||permitted(rows.getFirst()));
        if(!allowed)leases.remove(entry.getKey(),l);
        return allowed&&leases.get(entry.getKey())==l&&ticks.getAsLong()-l.born<TTL;
    }
    public synchronized Object start(String address) {
        String mac=DeviceDiagnosticsService.mac(address);Authorization auth=authorize(mac);
        prune();long now=wall.getAsLong(),tick=ticks.getAsLong();
        if(!captures.containsKey(mac)&&captures.size()>=64)throw new RenException("预览正忙，请稍后再试");
        leases.entrySet().removeIf(e->e.getValue().mac.equals(mac));
        Capture capture=captures.computeIfAbsent(mac,key->new Capture());
        String id=UUID.randomUUID().toString();
        leases.put(id,new Lease(mac,auth,SecurityUser.getUserId(),now+120000,tick,capture));
        return Map.of("id",id,"expiresAt",now+120000,"intervalMs",1200);
    }
    private Lease lease(String mac,String id) {
        Lease lease=leases.get(id);
        if(lease==null || !lease.mac.equals(mac) || !Objects.equals(lease.user,SecurityUser.getUserId())
            || ticks.getAsLong()-lease.born>=TTL){
            if(lease!=null && ticks.getAsLong()-lease.born>=TTL)leases.remove(id,lease);
            throw new RenException("预览已结束，请重新打开");
        }
        try{
            Authorization auth=authorize(mac);
            if(!lease.child.equals(auth.child())||lease.permissionRevision!=auth.permissionRevision()||lease.policyVersion!=auth.policyVersion())
                throw new RenException("设备归属或摄像头授权已更新，请重新打开预览");
        }
        catch(RenException denied){leases.remove(id,lease);throw denied;}
        return lease;
    }
    public Object frame(String address,String id) {
        String mac=DeviceDiagnosticsService.mac(address); Lease lease=lease(mac,id);
        Capture capture=lease.capture;
        if(!capture.busy.compareAndSet(false,true))throw new RenException("上一帧仍在处理中");
        try {
            long tick=ticks.getAsLong();
            if(capture.requested&&tick-capture.lastFrame<INTERVAL)throw new RenException("请稍后获取下一帧");
            capture.lastFrame=tick;capture.requested=true;
            lease(mac,id);
            var device=devices.getDeviceByMacAddress(mac);
            if(device==null)throw new RenException("设备已解绑");
            Object raw;
            try{raw=devices.callDeviceTool(device.getId(),"self.camera.preview_frame",Map.of("request_id",id));}
            catch(RenException unavailable){lease(mac,id);if(ticks.getAsLong()-lease.born<40_000_000_000L)return Map.of("waiting",true);throw unavailable;}
            lease(mac,id);
            if(raw==null&&ticks.getAsLong()-lease.born<40_000_000_000L)return Map.of("waiting",true);
            Map<?,?> value=raw instanceof Map<?,?> m?m:json.readValue(String.valueOf(raw),Map.class);
            if(value.containsKey("request_id")&&!id.equals(value.get("request_id")))
                throw new RenException("设备返回的预览已过期");
            if(Boolean.TRUE.equals(value.get("stopped"))){
                stopDevice(mac);throw new RenException("摄像头已在设备上关闭。需要预览时请重新打开");
            }
            if(Boolean.TRUE.equals(value.get("waiting"))){
                if(leases.get(id)!=lease||lease(mac,id)!=lease)throw new RenException("预览已结束");
                return Map.of("waiting",true);
            }
            String encoded=Objects.toString(value.get("jpeg"),"");
            if(encoded.length()>131072 || encoded.isBlank())throw new RenException("设备没有返回预览画面，请检查固件能力");
            byte[] bytes=Base64.getDecoder().decode(encoded);
            if(bytes.length<4 || bytes.length>98304 || bytes[0]!=(byte)0xff || bytes[1]!=(byte)0xd8
                || bytes[bytes.length-2]!=(byte)0xff || bytes[bytes.length-1]!=(byte)0xd9)
                throw new RenException("设备返回的画面格式无效");
            // Permission may be revoked during capture. Never release that stale frame.
            if(leases.get(id)!=lease || lease(mac,id)!=lease)throw new RenException("预览已结束");
            return Map.of("image","data:image/jpeg;base64,"+encoded,"capturedAt",wall.getAsLong(),"expiresAt",lease.expires);
        } catch(RenException e){throw e;}
        catch(Exception e){throw new RenException("暂时无法获取预览，请检查设备连接");}
        finally{capture.busy.set(false);}
    }
    public void stop(String address,String id) {
        String mac=DeviceDiagnosticsService.mac(address); Lease lease=leases.get(id);
        if(lease!=null && lease.mac.equals(mac) && Objects.equals(lease.user,SecurityUser.getUserId()))leases.remove(id,lease);
    }
    /** Local voice stop ends all browser leases; only an explicit new start can create another. */
    public synchronized void stopDevice(String address) {
        String mac=DeviceDiagnosticsService.mac(address);
        leases.entrySet().removeIf(e->e.getValue().mac.equals(mac));
    }
}
