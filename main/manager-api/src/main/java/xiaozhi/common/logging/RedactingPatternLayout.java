package xiaozhi.common.logging;

import ch.qos.logback.classic.PatternLayout;
import ch.qos.logback.classic.spi.ILoggingEvent;

/** Redact after formatting so throwable messages cannot bypass the protection. */
public class RedactingPatternLayout extends PatternLayout {
    @Override public String doLayout(ILoggingEvent event) {
        return SecretRedactor.redact(super.doLayout(event));
    }
}
