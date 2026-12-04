package xiaozhi.modules.device;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import java.util.Map;
import java.util.HashMap;
import java.util.UUID;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mockito.MockedStatic;
import xiaozhi.common.exception.ErrorCode;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.utils.MessageUtils;
import xiaozhi.modules.agent.service.AgentService;
import xiaozhi.modules.device.service.DeviceService;
import xiaozhi.modules.sys.dao.SysUserDao;
import xiaozhi.modules.sys.dto.SysUserDTO;
import xiaozhi.modules.sys.service.SysParamsService;
import xiaozhi.modules.sys.service.impl.SysUserServiceImpl;
import xiaozhi.support.IsolatedRedisFixture;

@DisplayName("用户密码校验与独立设备缓存测试")
public class DeviceTest {
    @Test public void testRejectWeakPassword() {
        var dao=mock(SysUserDao.class);var devices=mock(DeviceService.class);
        var agents=mock(AgentService.class);var params=mock(SysParamsService.class);
        var service=new SysUserServiceImpl(dao,devices,agents,params);
        var user=new SysUserDTO();user.setUsername("fixture-user");user.setPassword("weak-password-123");
        try(MockedStatic<MessageUtils> messages=mockStatic(MessageUtils.class)){
            var failure=assertThrows(RenException.class,()->service.save(user));
            assertEquals(ErrorCode.PASSWORD_WEAK_ERROR,failure.getCode());
            verifyNoInteractions(dao,devices,agents,params);
        }
    }
    @Test @DisplayName("设备激活信息使用真实序列化并保留过期时间")
    public void testWriteDeviceInfo() {
        try(var fixture=IsolatedRedisFixture.open()){
            String code=UUID.randomUUID().toString().replace("-","");
            String mac="00:11:22:33:44:66",dataKey="ota:activation:data:"+code,codeKey="ota:activation:code:"+code;
            var info=new HashMap<>(Map.of("mac_address",mac,"activation_code",code,"board","isolated-test-board","app_version","test-version"));
            try{
                fixture.redis.set(dataKey,info,300);fixture.redis.set(codeKey,mac,300);
                assertEquals(mac,fixture.redis.get(codeKey));assertEquals(info,fixture.redis.get(dataKey));
                assertTrue(fixture.ttl(dataKey)>0&&fixture.ttl(dataKey)<=300);
                assertTrue(fixture.ttl(codeKey)>0&&fixture.ttl(codeKey)<=300);
            }finally{fixture.redis.delete(dataKey);fixture.redis.delete(codeKey);}
        }
    }
}
