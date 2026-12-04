package xiaozhi.modules.pet;

import java.sql.Date;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.MonthDay;
import java.time.ZonedDateTime;
import java.sql.Timestamp;
import java.util.UUID;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

@Component
@RequiredArgsConstructor
public class PetReminders {
    private static final DateTimeFormatter TIME = DateTimeFormatter.ofPattern("HH:mm");
    private static final List<String> KINDS = List.of("BIRTHDAY", "STUDY", "REST");
    private final JdbcTemplate db;
    static String reply(String kind){return switch(kind){
        case "BIRTHDAY" -> "生日快乐！祝你今天有个开心的小惊喜。";
        case "STUDY" -> "到了设定的学习时间。准备好时，可以说开始今天的课程。";
        default -> "到了设定的休息时间。可以喝点水、伸伸懒腰，等想继续时再叫我。";
    };}

    /** A due occurrence is offered to one device, without claiming it was played. */
    public Map<String,Object> offer(String child,Object birthDate,String mac,ZonedDateTime now){
        LocalDate birth=birthDate instanceof Date d?d.toLocalDate():birthDate instanceof LocalDate d?d:null;
        for(var entry:settings(child).entrySet()){
            LocalDate day=occurrence(entry.getKey(),birth,now.toLocalDate(),LocalTime.parse(entry.getValue()),now.toLocalTime());
            if(day==null)continue;
            var last=db.queryForList("SELECT 1 FROM ai_pet_reminder WHERE child_id=? AND kind=? AND last_dispatched_day>=? FOR UPDATE",child,entry.getKey(),day);
            if(!last.isEmpty())continue;
            db.update("""
                INSERT IGNORE INTO ai_pet_reminder_delivery(id,child_id,kind,reminder_day,device_mac,expires_at,scheduled_time)
                VALUES(?,?,?,?,?,?,?)
                """,UUID.randomUUID().toString().replace("-",""),child,entry.getKey(),day,mac,Timestamp.from(now.toInstant().plusSeconds(90)),entry.getValue());
            db.update("""
                UPDATE ai_pet_reminder_delivery SET id=?,device_mac=?,expires_at=?,attempts=attempts+1,updated_at=?,scheduled_time=?,state='OFFERED'
                WHERE child_id=? AND kind=? AND reminder_day=? AND attempts<3
                  AND (state='CANCELLED' OR (state='OFFERED' AND expires_at<=?))
                """,UUID.randomUUID().toString().replace("-",""),mac,Timestamp.from(now.toInstant().plusSeconds(90)),Timestamp.from(now.toInstant()),entry.getValue(),child,entry.getKey(),day,Timestamp.from(now.toInstant()));
            var rows=db.queryForList("SELECT id,kind FROM ai_pet_reminder_delivery WHERE child_id=? AND kind=? AND reminder_day=? AND device_mac=? AND state='OFFERED' AND expires_at>? FOR UPDATE",child,entry.getKey(),day,mac,Timestamp.from(now.toInstant()));
            if(!rows.isEmpty())return rows.getFirst();
        }
        return Map.of();
    }
    public Map<String,String> take(String child,String mac,String id,ZonedDateTime now){
        var rows=db.queryForList("SELECT d.kind,d.scheduled_time,d.reminder_day,c.birth_date FROM ai_pet_reminder_delivery d JOIN ai_monitor_child c ON c.id=d.child_id WHERE d.id=? AND d.child_id=? AND d.device_mac=? AND d.state='OFFERED' AND d.expires_at>? FOR UPDATE",id,child,mac,Timestamp.from(now.toInstant()));
        if(rows.isEmpty())return Map.of();
        var row=rows.getFirst();String kind=row.get("kind").toString(),time=settings(child).get(kind);
        if(time==null||!java.util.Objects.equals(time,row.get("scheduled_time")))return Map.of();
        LocalDate birth=row.get("birth_date") instanceof Date d?d.toLocalDate():row.get("birth_date") instanceof LocalDate d?d:null;
        LocalDate day=occurrence(kind,birth,now.toLocalDate(),LocalTime.parse(time),now.toLocalTime());
        if(day==null||!day.equals(((Date)row.get("reminder_day")).toLocalDate()))return Map.of();
        if(db.update("UPDATE ai_pet_reminder_delivery SET state='SENT',updated_at=? WHERE id=? AND state='OFFERED'",Timestamp.from(now.toInstant()),id)!=1)return Map.of();
        db.update("UPDATE ai_pet_reminder SET last_dispatched_day=? WHERE child_id=? AND kind=? AND (last_dispatched_day IS NULL OR last_dispatched_day<?)",day,child,kind,day);
        return Map.of("id",id,"kind",kind,"reply",reply(kind));
    }
    public boolean acknowledge(String child,String mac,String id,String state){
        if(!List.of("PLAYED","INTERRUPTED").contains(state))return false;
        int changed=db.update("UPDATE ai_pet_reminder_delivery SET state=?,updated_at=CURRENT_TIMESTAMP(3) WHERE id=? AND child_id=? AND device_mac=? AND state='SENT'",state,id,child,mac);
        return changed==1||!db.queryForList("SELECT 1 FROM ai_pet_reminder_delivery WHERE id=? AND child_id=? AND device_mac=? AND state=?",id,child,mac,state).isEmpty();
    }

    public Map<String,String> settings(String child) {
        var times = new LinkedHashMap<String,String>();
        for (var row : db.queryForList("SELECT kind,remind_at FROM ai_pet_reminder WHERE child_id=? AND remind_at<>'' FOR UPDATE", child))
            times.put(row.get("kind").toString(), row.get("remind_at").toString());
        return times;
    }

    public void save(String child, Object raw) {
        if (!(raw instanceof Map<?,?> values) || !KINDS.containsAll(values.keySet()))
            throw new RenException("提醒设置无效");
        // Validate the complete form before changing any occurrence or setting.
        for(Object value:values.values())
            if(value!=null&&!"".equals(value)&&(!(value instanceof String time)||!time.matches("(?:[01]\\d|2[0-3]):[0-5]\\d")))
                throw new RenException("提醒时间应为有效的 HH:mm");
        for (String kind : KINDS) {
            Object value = values.get(kind);
            String next=value==null?"":value.toString();
            db.update("UPDATE ai_pet_reminder_delivery SET state='CANCELLED',updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=? AND kind=? AND state='OFFERED' AND (scheduled_time IS NULL OR scheduled_time<>? OR ?='')",child,kind,next,next);
            if (value == null || "".equals(value)) {
                db.update("UPDATE ai_pet_reminder SET remind_at='' WHERE child_id=? AND kind=?", child, kind);
                continue;
            }
            db.update("""
                INSERT INTO ai_pet_reminder(child_id,kind,remind_at) VALUES(?,?,?)
                ON DUPLICATE KEY UPDATE remind_at=VALUES(remind_at)
                """, child, kind, next);
        }
    }

    public Map<String,String> dispatch(String child, Object birthDate, ZonedDateTime now) {
        LocalDate today = now.toLocalDate();
        LocalDate birthday = birthDate instanceof Date date ? date.toLocalDate()
            : birthDate instanceof LocalDate date ? date : null;
        var times = settings(child);
        for (String kind : KINDS) {
            String time = times.get(kind);
            if(time==null)continue;
            LocalDate day=occurrence(kind,birthday,today,LocalTime.parse(time),now.toLocalTime());
            if(day==null)continue;
            int changed = db.update("""
                UPDATE ai_pet_reminder SET last_dispatched_day=?
                WHERE child_id=? AND kind=? AND remind_at=?
                  AND (last_dispatched_day IS NULL OR last_dispatched_day<?)
                  AND NOT EXISTS (SELECT 1 FROM ai_pet_reminder_delivery d WHERE d.child_id=? AND d.kind=? AND d.reminder_day=? AND d.state<>'CANCELLED')
                """, day, child, kind, time, day,child,kind,day);
            if (changed == 1) return Map.of("kind",kind,"reply",switch (kind) {
                case "BIRTHDAY" -> "生日快乐！祝你今天有个开心的小惊喜。";
                case "STUDY" -> "到了设定的学习时间。准备好时，可以说开始今天的课程。";
                default -> "到了设定的休息时间。可以喝点水、伸伸懒腰，等想继续时再叫我。";
            });
        }
        return Map.of();
    }

    static boolean due(String kind, LocalDate birthday, LocalDate today, LocalTime scheduled, LocalTime current) {
        return occurrence(kind,birthday,today,scheduled,current)!=null;
    }
    static LocalDate occurrence(String kind,LocalDate birthday,LocalDate today,LocalTime scheduled,LocalTime current){
        long delay = current.toSecondOfDay() - scheduled.toSecondOfDay();
        LocalDate day=today;
        if(delay<0){day=day.minusDays(1);delay+=24*60*60;}
        if(delay>=15*60||("BIRTHDAY".equals(kind)&&(birthday==null||!MonthDay.from(birthday).equals(MonthDay.from(day)))))return null;
        return day;
    }
}
