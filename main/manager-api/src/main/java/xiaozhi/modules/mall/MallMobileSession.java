package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

@Component
public class MallMobileSession {
    final MallStore s;

    public MallMobileSession(MallStore s) {
        this.s = s;
    }

    String ticket(long u, String bearer) {
        String ticket = id() + id();
        s.db.update(
                "INSERT INTO mall_mobile_ticket(digest,user_id,token_hash,expires_at)"
                        + " VALUES(SHA2(?,256),?,SHA2(?,256),DATE_ADD(NOW(),INTERVAL 60 SECOND))",
                ticket,
                u,
                bearer);
        return ticket;
    }

    @Transactional
    public String exchange(String ticket) {
        String session = "ms_" + id() + id();
        int added =
                s.db.update(
                        """
INSERT INTO mall_mobile_session(digest,user_id,token_hash,expires_at)
SELECT SHA2(?,256),user_id,token_hash,DATE_ADD(NOW(),INTERVAL 4 HOUR) FROM mall_mobile_ticket
WHERE digest=SHA2(?,256) AND expires_at>NOW() FOR UPDATE
""",
                        session,
                        ticket);
        if (added != 1
                || s.db.update("DELETE FROM mall_mobile_ticket WHERE digest=SHA2(?,256)", ticket)
                        != 1) throw problem("商城入口已过期，请从 APP 重新进入");
        return session;
    }
}
