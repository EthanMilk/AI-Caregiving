package xiaozhi.modules.sys;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import org.junit.jupiter.api.*;
import org.mockito.MockedStatic;
import xiaozhi.common.exception.ErrorCode;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.utils.MessageUtils;
import xiaozhi.modules.security.controller.LoginController;
import xiaozhi.modules.security.dto.LoginDTO;
import xiaozhi.modules.security.dto.SmsVerificationDTO;
import xiaozhi.modules.security.service.CaptchaService;
import xiaozhi.modules.security.service.SysUserTokenService;
import xiaozhi.modules.sys.dto.RetrievePasswordDTO;
import xiaozhi.modules.sys.dto.SysUserDTO;
import xiaozhi.modules.sys.service.*;

/** Controller guards have no dependency on a running application or database. */
class loginControllerTest {
    SysUserService users;SysParamsService params;CaptchaService captcha;LoginController controller;
    MockedStatic<MessageUtils> messages;
    @BeforeEach void setup(){
        users=mock(SysUserService.class);params=mock(SysParamsService.class);captcha=mock(CaptchaService.class);
        controller=new LoginController(users,mock(SysUserTokenService.class),captcha,params,mock(SysDictDataService.class));
        messages=mockStatic(MessageUtils.class);
    }
    @AfterEach void close(){messages.close();}
    @Test void testRegister(){
        when(users.getAllowUserRegister()).thenReturn(false);
        var dto=new LoginDTO();dto.setUsername("fixture-user");dto.setPassword("fixture-password");
        assertEquals(ErrorCode.USER_REGISTER_DISABLED,assertThrows(RenException.class,()->controller.register(dto)).getCode());
        verifyNoInteractions(captcha,params);verify(users,never()).save(any(SysUserDTO.class));
    }
    @Test void testSmsVerification(){
        when(captcha.validate("fixture-captcha","abcd",false)).thenReturn(false);
        assertEquals(ErrorCode.SMS_CAPTCHA_ERROR,assertThrows(RenException.class,()->controller.smsVerification(sms())).getCode());
        verify(captcha,never()).sendSMSValidateCode(anyString());verifyNoInteractions(params,users);
    }
    @Test void enabledSmsRequestDelegatesExactlyOnceAfterCaptchaValidation(){
        when(captcha.validate("fixture-captcha","abcd",false)).thenReturn(true);
        when(params.getValueObject(anyString(),eq(Boolean.class))).thenReturn(true);
        assertEquals(0,controller.smsVerification(sms()).getCode());
        verify(captcha).sendSMSValidateCode("+8613800138000");
    }
    @Test void testRetrievePassword(){
        when(params.getValueObject(anyString(),eq(Boolean.class))).thenReturn(true);
        var user=new SysUserDTO();user.setId(123L);when(users.getByUsername("+8613800138000")).thenReturn(user);
        var dto=new RetrievePasswordDTO();dto.setPhone("+8613800138000");dto.setCode("fixture-code");
        dto.setPassword("Fixture!Password123");dto.setCaptchaId("fixture-captcha");
        when(captcha.validateSMSValidateCode(dto.getPhone(),dto.getCode(),false)).thenReturn(false);
        assertEquals(ErrorCode.SMS_CODE_ERROR,assertThrows(RenException.class,()->controller.retrievePassword(dto)).getCode());
        verify(users,never()).changePasswordDirectly(anyLong(),anyString());
        verify(captcha,never()).validate(anyString(),anyString(),anyBoolean());
    }
    private SmsVerificationDTO sms(){
        var value=new SmsVerificationDTO();value.setPhone("+8613800138000");
        value.setCaptchaId("fixture-captcha");value.setCaptcha("abcd");return value;
    }
}
