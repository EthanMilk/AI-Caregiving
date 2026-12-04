package xiaozhi.modules.monitor;

import java.time.LocalTime;
import java.time.ZoneId;
import java.util.LinkedHashMap;
import java.util.concurrent.ThreadLocalRandom;

/** Short wake acknowledgements only; no model call, conversation or evidence. */
final class MonitorWakeGreeting {
    private record Previous(String session, int index, String text) { }
    private static final LinkedHashMap<String, Previous> RECENT = new LinkedHashMap<>(32, .75f, true);

    private MonitorWakeGreeting() { }

    static synchronized String next(String device, String session) {
        Previous old = RECENT.get(device);
        if (old != null && old.session().equals(session)) return old.text();
        int hour = LocalTime.now(ZoneId.of("Asia/Shanghai")).getHour();
        String period = hour < 6 ? "嗨" : hour < 12 ? "早上好" : hour < 18 ? "下午好" : "晚上好";
        String[] options = {
            "来啦，我在听呢。", "嗯，我在这儿，慢慢说。", "嗨，见到你真好。",
            "我听着呢，想聊什么？", "在呢，把想说的告诉我吧。", period + "，我在呢。",
            "听见你叫我啦，聊聊吧。", "我来啦，准备听你说啦。"
        };
        int choice = ThreadLocalRandom.current().nextInt(options.length - (old == null ? 0 : 1));
        if (old != null && choice >= old.index()) choice++;
        String text = options[choice];
        RECENT.put(device, new Previous(session, choice, text));
        while (RECENT.size() > 256) RECENT.remove(RECENT.keySet().iterator().next());
        return text;
    }
}
