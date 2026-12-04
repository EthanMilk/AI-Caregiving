package xiaozhi.modules.device.controller;

import jakarta.servlet.http.HttpServletRequest;
import java.net.InetAddress;
import lombok.RequiredArgsConstructor;
import org.apache.shiro.authz.annotation.RequiresPermissions;
import org.springframework.web.bind.annotation.*;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.device.service.CameraPreviewService;

@RestController
@RequiredArgsConstructor
@RequestMapping("/device/camera/{mac}")
@RequiresPermissions("sys:role:normal")
public class CameraPreviewController {
    private final CameraPreviewService service;
    @org.springframework.beans.factory.annotation.Value("${xiaozhi.camera.remote-preview-enabled:false}")
    private boolean remotePreviewEnabled;
    @ModelAttribute public void noStore(jakarta.servlet.http.HttpServletResponse response){response.setHeader("Cache-Control","private, no-store");response.setHeader("Pragma","no-cache");}
    static void local(HttpServletRequest request){
        try {
            var peers=new java.util.ArrayList<String>();peers.add(request.getRemoteAddr());
            for(String header:java.util.List.of("X-Forwarded-For","X-Real-IP")){
                String forwarded=request.getHeader(header);
                if(forwarded!=null){if(forwarded.length()>512)throw new IllegalArgumentException();peers.addAll(java.util.List.of(forwarded.split(",")));}
            }
            if(peers.size()>10)throw new IllegalArgumentException();
            for(String value:peers){
                String peer=value==null?"":value.strip();
                if(peer.isBlank() || peer.length()>64 || !peer.matches("[0-9a-fA-F:.%]+"))throw new IllegalArgumentException();
                var address=InetAddress.getByName(peer);
                boolean privateV6=address.getAddress().length==16 && (address.getAddress()[0]&0xfe)==0xfc;
                if(!address.isLoopbackAddress()&&!address.isSiteLocalAddress()&&!address.isLinkLocalAddress()&&!privateV6)throw new IllegalArgumentException();
            }
        }catch(Exception e){throw new RenException("实时预览仅限局域网访问");}
    }
    void access(HttpServletRequest request){
        try{local(request);return;}catch(RenException outsideLan){
            // Require TLS on this connector, not a client-supplied forwarded
            // scheme. TLS offloading is deliberately not trusted by default.
            Object cipher=request.getAttribute("jakarta.servlet.request.cipher_suite");
            if(!remotePreviewEnabled)throw outsideLan;
            if(!request.isSecure()||!(cipher instanceof String suite)||suite.isBlank())
                throw new RenException("远程预览需要服务端已配置的 HTTPS 安全连接");
        }
    }
    @PostMapping("/preview") public Result<Object> start(@PathVariable String mac,HttpServletRequest request){access(request);return new Result<Object>().ok(service.start(mac));}
    @PostMapping("/preview/{id}/frame") public Result<Object> frame(@PathVariable String mac,@PathVariable String id,HttpServletRequest request){access(request);return new Result<Object>().ok(service.frame(mac,id));}
    @DeleteMapping("/preview/{id}") public Result<Object> stop(@PathVariable String mac,@PathVariable String id){service.stop(mac,id);return new Result<>();}
}
