package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import jakarta.servlet.*;
import jakarta.servlet.http.*;

import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.*;

@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 10)
public class MallMobileFilter extends OncePerRequestFilter {
    final MallStore s;

    public MallMobileFilter(MallStore s) {
        this.s = s;
    }

    @Override
    protected void doFilterInternal(
            HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        String path = req.getRequestURI().substring(req.getContextPath().length());
        String header = req.getHeader("Authorization");
        if (!path.startsWith("/mall/")
                || path.startsWith("/mall/admin")
                || path.startsWith("/mall/mobile-")
                || header == null
                || !header.startsWith("Bearer ms_")) {
            chain.doFilter(req, res);
            return;
        }
        var row =
                s.one(
                        """
SELECT t.token FROM mall_mobile_session m JOIN sys_user_token t ON t.user_id=m.user_id AND SHA2(t.token,256)=m.token_hash
WHERE m.digest=SHA2(?,256) AND m.expires_at>NOW() AND t.expire_date>NOW()
""",
                        header.substring(7));
        if (row == null) {
            res.sendError(401);
            return;
        }
        chain.doFilter(
                new HttpServletRequestWrapper(req) {
                    @Override
                    public String getHeader(String key) {
                        return key.equalsIgnoreCase("Authorization")
                                ? "Bearer " + row.get("token")
                                : super.getHeader(key);
                    }
                },
                res);
    }
}
