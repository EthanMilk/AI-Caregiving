package xiaozhi.common.logging;

import ch.qos.logback.classic.LoggerContext;
import ch.qos.logback.classic.spi.LoggingEvent;
import ch.qos.logback.classic.Level;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class SecretRedactorTest {
    @Test void unlabelledKnownSecretsAreRemovedWithoutChangingTheirSource() {
        String value="local-service-credential-for-log-check";
        SecretRedactor.register(value);
        assertEquals("Parameters: [REDACTED](String), latencyMs=12", SecretRedactor.redact("Parameters: "+value+"(String), latencyMs=12"));
        assertEquals("local-service-credential-for-log-check",value);
    }
    @Test void redactsSqlJsonHeadersAndProviderKeysWithoutDroppingDiagnostics() {
        String secret="sk-"+"a".repeat(32);
        String message="Parameters: {\"api_key\":\""+secret+"\",\"model_name\":\"glm-4.5-flash\"}, password=p@ssword; Authorization: Bearer abc.def\nHTTP 429";
        String rendered=SecretRedactor.redact(message);
        assertFalse(rendered.contains(secret));assertFalse(rendered.contains("p@ssword"));assertFalse(rendered.contains("abc.def"));
        assertTrue(rendered.contains("glm-4.5-flash"));assertTrue(rendered.contains("HTTP 429"));
        assertFalse(SecretRedactor.redact("remote error "+"a".repeat(32)+"."+"b".repeat(16)).contains("b".repeat(16)));
    }
    @Test void exceptionStacksAreRedactedAndOrdinaryNumbersSurvive() {
        var context=new LoggerContext();var layout=new RedactingPatternLayout();layout.setContext(context);layout.setPattern("%msg%n%ex");layout.start();
        String secret="sk-"+"z".repeat(32);
        var event=new LoggingEvent("test",context.getLogger("test"),Level.ERROR,"latencyMs=500",new IllegalStateException("upstream "+secret),null);
        String output=layout.doLayout(event);assertTrue(output.contains("latencyMs=500"));assertTrue(output.contains("IllegalStateException"));assertFalse(output.contains(secret));
        layout.stop();context.stop();
    }
}
