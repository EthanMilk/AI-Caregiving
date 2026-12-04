package xiaozhi.modules.mall;

import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;

import java.net.URI;

@RestController
public class MallPaymentReturn {
    private final MallPayments payments;

    public MallPaymentReturn(MallPayments payments) {
        this.payments = payments;
    }

    @GetMapping("/mall-ui/return/{order:[a-f0-9]{32}}")
    public ResponseEntity<Void> redirect(
            @PathVariable String order, @RequestParam(defaultValue = "web") String surface) {
        return ResponseEntity.status(HttpStatus.FOUND)
                .cacheControl(CacheControl.noStore())
                .location(URI.create(payments.destination(order, "app".equals(surface))))
                .build();
    }
}
