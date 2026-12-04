package xiaozhi.common.utils;

import static org.junit.jupiter.api.Assertions.*;
import java.util.Locale;
import java.util.ResourceBundle;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.validator.ValidatorUtils;
import xiaozhi.modules.sys.dto.RetrievePasswordDTO;

class ValidationLocaleIsolationTest {
    private RetrievePasswordDTO valid(){
        var value=new RetrievePasswordDTO();value.setPhone("+8613800138000");value.setCode("fixture-code");
        value.setPassword("fixture-password");value.setCaptchaId("fixture-captcha");return value;
    }
    @Test void aRequestLocaleCannotChangeTheProcessDefault(){
        Locale original=Locale.getDefault();
        Locale request=original.equals(Locale.JAPANESE)?Locale.ENGLISH:Locale.JAPANESE;
        try{
            LocaleContextHolder.setLocale(request);
            ValidatorUtils.validateEntity(valid());
            assertEquals(original,Locale.getDefault());
        }finally{LocaleContextHolder.resetLocaleContext();Locale.setDefault(original);}
    }
    @Test void aSharedValidatorKeepsMessagesInEachRequestLanguage(){
        Locale original=Locale.getDefault();
        try{
            for(Locale language:new Locale[]{Locale.SIMPLIFIED_CHINESE,Locale.ENGLISH,Locale.SIMPLIFIED_CHINESE}){
                LocaleContextHolder.setLocale(language);
                var value=valid();value.setCaptchaId("");
                var error=assertThrows(RenException.class,()->ValidatorUtils.validateEntity(value));
                assertEquals(ResourceBundle.getBundle("i18n/validation",language).getString("sysuser.uuid.require"),error.getMessage());
                assertEquals(original,Locale.getDefault());
            }
        }finally{LocaleContextHolder.resetLocaleContext();Locale.setDefault(original);}
    }
}
