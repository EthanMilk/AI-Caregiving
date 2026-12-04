package xiaozhi.modules.monitor;

import jakarta.annotation.PreDestroy;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import lombok.RequiredArgsConstructor;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class MonitorSupportWorker {
    private final MonitorInbox inbox;
    private final MonitorPeriodReviews reviews;
    private final AtomicBoolean busy=new AtomicBoolean();
    private final ExecutorService executor=Executors.newSingleThreadExecutor(r->{Thread t=new Thread(r,"monitor-support-worker");t.setDaemon(true);return t;});
    @Scheduled(fixedDelay=5000,initialDelay=20000) public void notifications(){
        try{inbox.reconcile();}catch(Exception e){org.slf4j.LoggerFactory.getLogger(getClass()).warn("Site inbox will retry ({})",e.getClass().getSimpleName());}
    }
    @Scheduled(fixedDelay=5000,initialDelay=20000) public void tick(){
        if(!busy.compareAndSet(false,true))return;
        executor.submit(()->{
            try{reviews.queueDue();reviews.processOne();}
            catch(Exception e){org.slf4j.LoggerFactory.getLogger(getClass()).warn("Support reconciliation will retry ({})",e.getClass().getSimpleName());}
            finally{busy.set(false);}
        });
    }
    @PreDestroy public void close(){executor.shutdownNow();}
}
