package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import xiaozhi.common.constant.Constant;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.sys.service.SysParamsService;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class DeviceControlBridgeTest {
    @Test void authenticatedHttpPreservesResultAndOnlyDefinitiveOfflinePermitsFallback() throws Exception {
        var params=mock(SysParamsService.class);
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        var status=new AtomicInteger(200);
        var method=new AtomicReference<String>();
        server.createContext("/internal/devices/30:ed:a0:2b:76:d0/tools", exchange->{
            assertEquals("Bearer private-server",exchange.getRequestHeaders().getFirst("Authorization"));
            method.set(exchange.getRequestMethod());
            byte[] response="{\"tools\":[],\"result\":false}".getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(status.get(),response.length);
            try(var out=exchange.getResponseBody()){out.write(response);}
        });
        server.start();
        try {
            when(params.getValue("server.device_control_api",true)).thenReturn("http://127.0.0.1:"+server.getAddress().getPort());
            when(params.getValue(Constant.SERVER_SECRET,false)).thenReturn("private-server");
            var bridge=new DeviceControlBridge(params,new ObjectMapper());
            assertNotNull(bridge.list("30:ed:a0:2b:76:d0"));assertEquals("GET",method.get());
            assertEquals(false,bridge.call("30:ed:a0:2b:76:d0","self.get_device_status",Map.of()).get("result"));assertEquals("POST",method.get());
            status.set(404);assertNull(bridge.call("30:ed:a0:2b:76:d0","self.reboot",Map.of()));
            for(int failure:new int[]{401,409,500,502,504}){
                status.set(failure);
                assertThrows(RenException.class,()->bridge.call("30:ed:a0:2b:76:d0","self.reboot",Map.of()));
            }
        } finally {server.stop(0);}
    }
    @Test void disabledOrInvalidBridgeCannotLeakCredentialToAnotherPath() {
        var params=mock(SysParamsService.class);var bridge=new DeviceControlBridge(params,new ObjectMapper());
        assertNull(bridge.list("30:ed:a0:2b:76:d0"));
        for(String endpoint:new String[]{"file:///tmp/data","http://user:password@localhost","http://localhost?redirect=evil","http://localhost/other"}){
            when(params.getValue("server.device_control_api",true)).thenReturn(endpoint);
            assertThrows(RenException.class,()->bridge.list("30:ed:a0:2b:76:d0"));
        }
    }
}
