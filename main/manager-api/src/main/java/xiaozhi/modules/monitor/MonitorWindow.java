package xiaozhi.modules.monitor;

import java.sql.Timestamp;
import java.time.*;
import java.util.List;
import java.util.Set;
import xiaozhi.common.exception.RenException;

/** The filter is applied in SQL before counting/paging, in the product's display timezone. */
final class MonitorWindow {
    private MonitorWindow() {}
    static String where(String column, int days, List<Object> args) {
        if (!Set.of(0, 7, 30, 90).contains(days)) throw new RenException("时间范围无效");
        if (days == 0) return "";
        LocalDate today = LocalDate.now(ChildAgeStages.ZONE);
        args.add(Timestamp.from(today.minusDays(days - 1L).atStartOfDay(ChildAgeStages.ZONE).toInstant()));
        args.add(Timestamp.from(today.plusDays(1).atStartOfDay(ChildAgeStages.ZONE).toInstant()));
        return " AND " + column + ">=? AND " + column + "<?";
    }
}
