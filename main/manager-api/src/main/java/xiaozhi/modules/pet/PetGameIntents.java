package xiaozhi.modules.pet;

/** One observed homophone in an entire affirmative request; never rewrites ASR. */
final class PetGameIntents {
    private PetGameIntents() { }

    static boolean observedRequest(String content) {
        return "来个支识游戏".equals(content) || "来个支识游戏。".equals(content);
    }
}
