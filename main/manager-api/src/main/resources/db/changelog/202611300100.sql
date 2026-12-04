CREATE TABLE mall_config (
  kind varchar(24) NOT NULL, id varchar(64) NOT NULL, title varchar(120) NOT NULL,
  enabled boolean NOT NULL DEFAULT true, sort_no int NOT NULL DEFAULT 0, data json NOT NULL,
  PRIMARY KEY(kind,id), KEY mall_config_listing(kind,enabled,sort_no)
) ENGINE=InnoDB;
CREATE TABLE mall_product (
  id varchar(32) PRIMARY KEY, title varchar(100) NOT NULL, category varchar(64) NOT NULL,
  published boolean NOT NULL DEFAULT false, archived boolean NOT NULL DEFAULT false, kind varchar(16) NOT NULL, cover varchar(500) NOT NULL,
  details json NOT NULL, original_cents int NOT NULL DEFAULT 0, sold int NOT NULL DEFAULT 0,
  rank_no int NOT NULL DEFAULT 0, created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY mall_catalog(published,category,rank_no), KEY mall_sales(published,sold)
) ENGINE=InnoDB;
CREATE TABLE mall_offer (
  product_id varchar(32) NOT NULL, mode varchar(12) NOT NULL, points int NOT NULL, cents int NOT NULL,
  stock int NOT NULL, warning int NOT NULL DEFAULT 3, enabled boolean NOT NULL DEFAULT true,
  PRIMARY KEY(product_id,mode), FOREIGN KEY(product_id) REFERENCES mall_product(id)
) ENGINE=InnoDB;
CREATE TABLE mall_stock_log (
  id bigint AUTO_INCREMENT PRIMARY KEY, product_id varchar(32) NOT NULL, mode varchar(12) NOT NULL,
  delta int NOT NULL, reason varchar(150) NOT NULL, actor bigint NOT NULL, created_at datetime(3) DEFAULT CURRENT_TIMESTAMP(3),
  KEY mall_stock_item(product_id,id)
) ENGINE=InnoDB;
CREATE TABLE mall_wallet (user_id bigint PRIMARY KEY, created_at datetime(3) DEFAULT CURRENT_TIMESTAMP(3)) ENGINE=InnoDB;
CREATE TABLE mall_lot (
  id bigint AUTO_INCREMENT PRIMARY KEY, user_id bigint NOT NULL, granted int NOT NULL, available int NOT NULL,
  expires_at datetime(3) NOT NULL, KEY mall_lot_spend(user_id,expires_at,id), KEY mall_lot_expiry(expires_at)
) ENGINE=InnoDB;
CREATE TABLE mall_ledger (
  id bigint AUTO_INCREMENT PRIMARY KEY, user_id bigint NOT NULL, event_key varchar(120) NOT NULL, kind varchar(24) NOT NULL,
  delta int NOT NULL, note varchar(200) NOT NULL, created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY mall_once(user_id,event_key), KEY mall_ledger_time(user_id,kind,created_at), KEY mall_all_ledger(created_at)
) ENGINE=InnoDB;
CREATE TABLE mall_allocation (
  order_id varchar(32) NOT NULL, lot_id bigint NOT NULL, quantity int NOT NULL, returned int NOT NULL DEFAULT 0,
  PRIMARY KEY(order_id,lot_id)
) ENGINE=InnoDB;
CREATE TABLE mall_address (
  id varchar(32) PRIMARY KEY, user_id bigint NOT NULL, address_cipher text NOT NULL, is_default boolean NOT NULL,
  KEY mall_address_user(user_id)
) ENGINE=InnoDB;
CREATE TABLE mall_cart (user_id bigint NOT NULL, product_id varchar(32) NOT NULL, mode varchar(12) NOT NULL,
  qty int NOT NULL, PRIMARY KEY(user_id,product_id,mode)) ENGINE=InnoDB;
CREATE TABLE mall_favorite (user_id bigint NOT NULL, product_id varchar(32) NOT NULL, PRIMARY KEY(user_id,product_id)) ENGINE=InnoDB;
CREATE TABLE mall_order (
  id varchar(32) PRIMARY KEY, user_id bigint NOT NULL, request_key varchar(64) NOT NULL, status varchar(20) NOT NULL,
  points int NOT NULL, cents int NOT NULL, freight int NOT NULL, discount_cents int NOT NULL,
  address_cipher text, phone_hash char(64), note text, staff_note text,
  carrier varchar(64), tracking varchar(80), channel varchar(16), trade_id text, trade_hash char(64),
  paid_at datetime(3), shipped_at datetime(3), completed_at datetime(3), closed_at datetime(3),
  expires_at datetime(3) NOT NULL, created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY mall_order_request(user_id,request_key), UNIQUE KEY mall_provider_trade(channel,trade_hash), KEY mall_phone(phone_hash),
  KEY mall_order_user(user_id,created_at), KEY mall_order_state(status,expires_at)
) ENGINE=InnoDB;
CREATE TABLE mall_order_item (
  id bigint AUTO_INCREMENT PRIMARY KEY, order_id varchar(32) NOT NULL, product_id varchar(32) NOT NULL,
  title varchar(100) NOT NULL, cover varchar(500) NOT NULL, mode varchar(12) NOT NULL, kind varchar(16) NOT NULL,
  qty int NOT NULL, points int NOT NULL, cents int NOT NULL, delivery varchar(500) NOT NULL DEFAULT '',
  KEY mall_items(order_id), KEY mall_items_product(product_id)
) ENGINE=InnoDB;
CREATE TABLE mall_after_sale (
  id varchar(32) PRIMARY KEY, order_id varchar(32) NOT NULL, user_id bigint NOT NULL, status varchar(24) NOT NULL,
  kind varchar(20) NOT NULL, reason varchar(250) NOT NULL, decision varchar(250) NOT NULL DEFAULT '',
  cash_cents int NOT NULL, points int NOT NULL, return_tracking varchar(100) DEFAULT NULL,
  created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY mall_after_order(order_id), KEY mall_after_pending(status,updated_at)
) ENGINE=InnoDB;
CREATE TABLE mall_review (
  order_item bigint PRIMARY KEY, product_id varchar(32) NOT NULL, user_id bigint NOT NULL, stars int NOT NULL,
  body varchar(500) NOT NULL, created_at datetime(3) DEFAULT CURRENT_TIMESTAMP(3), KEY mall_reviews_product(product_id,created_at)
) ENGINE=InnoDB;
CREATE TABLE mall_message (
  id bigint AUTO_INCREMENT PRIMARY KEY, user_id bigint NOT NULL, source_key varchar(120) NOT NULL, body varchar(300) NOT NULL,
  is_read boolean NOT NULL DEFAULT false, pushed boolean NOT NULL DEFAULT false, created_at datetime(3) DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY mall_message_once(user_id,source_key), KEY mall_message_user(user_id,id)
) ENGINE=InnoDB;
CREATE TABLE mall_push_device (cid varchar(128) PRIMARY KEY,user_id bigint NOT NULL,KEY mall_push_user(user_id)) ENGINE=InnoDB;
CREATE TABLE mall_operator (user_id bigint NOT NULL, role_id varchar(64) NOT NULL, PRIMARY KEY(user_id,role_id)) ENGINE=InnoDB;
CREATE TABLE mall_audit (
  id bigint AUTO_INCREMENT PRIMARY KEY, actor bigint NOT NULL, action varchar(48) NOT NULL, target varchar(100) NOT NULL,
  description varchar(250) NOT NULL, created_at datetime(3) DEFAULT CURRENT_TIMESTAMP(3), KEY mall_audit_time(created_at)
) ENGINE=InnoDB;
CREATE TABLE mall_visit (user_id bigint NOT NULL, day_key date NOT NULL, views int NOT NULL, PRIMARY KEY(day_key,user_id)) ENGINE=InnoDB;
CREATE TABLE mall_help_ticket (
  id varchar(32) PRIMARY KEY, user_id bigint NOT NULL, question varchar(500) NOT NULL, answer varchar(1000) NOT NULL DEFAULT '',
  created_at datetime(3) DEFAULT CURRENT_TIMESTAMP(3),KEY mall_help_user(user_id,created_at)
) ENGINE=InnoDB;
CREATE TABLE mall_tracking_cache (order_id varchar(32) PRIMARY KEY, data json NOT NULL, fetched_at datetime(3) NOT NULL) ENGINE=InnoDB;
INSERT INTO mall_config(kind,id,title,sort_no,data) VALUES
('CATEGORY','picture','绘本故事',1,'{"icon":"📖"}'),('CATEGORY','science','科普读物',2,'{"icon":"🌙"}'),
('CATEGORY','toy','益智教具',3,'{"icon":"🌈"}'),('CATEGORY','parent','育儿书籍',4,'{"icon":"🌱"}'),
('RECOMMEND','featured','为你推荐',1,'{"placement":"featured","sort":"rank"}'),
('RECOMMEND','newest','新品推荐',2,'{"placement":"new","sort":"new"}'),
('RECOMMEND','popular','热销排行',3,'{"placement":"sales","sort":"sales"}'),
('BANNER','forest','森林绘本精选',1,'{"image":"art:forest","target":"category:picture","action":"逛逛绘本","seconds":5}'),
('BANNER','stars','一起认识星空',2,'{"image":"art:star","target":"category:science","action":"探索科普","seconds":5}'),
('BANNER','rainbow','动手玩出彩虹',3,'{"image":"art:rainbow","target":"category:toy","action":"看看教具","seconds":5}'),
('RULE','wallet','积分规则',0,'{"months":12,"login":2,"monitor":2,"lesson":10,"interaction":3,"milestone":20,"dailyCap":100,"freight":0,"freeAt":0,"maxDailyOrders":30}'),
('ROLE','goods','商品运营',1,'{"permissions":["GOODS"]}'),('ROLE','content','内容运营',2,'{"permissions":["CONTENT"]}'),
('ROLE','orders','订单客服',3,'{"permissions":["ORDERS","SUPPORT"]}'),('ROLE','finance','财务人员',4,'{"permissions":["FINANCE"]}'),
('ROLE','admin','系统管理员',5,'{"permissions":["SYSTEM","GOODS","CONTENT","ORDERS","SUPPORT","FINANCE"]}'),
('HELP','help','商城帮助中心',0,'{"body":"积分可用于兑换知识商品。商品页列出可用的购买方式，订单中可查询物流、联系客户服务及申请售后。"}');
INSERT INTO mall_product(id,title,category,published,kind,cover,details,original_cents,rank_no) VALUES
('forest-book','小狐狸的森林','picture',1,'PHYSICAL','art:fox','{"age":"3–6岁","description":"跟着小狐狸穿过四季的森林，在图画中认识自然。","spec":"精装绘本 · 1册","shipping":"实物配送","gallery":[]}',2900,1),
('star-guide','星空观察手册','science',1,'PHYSICAL','art:star','{"age":"6–9岁","description":"从月相到星座，记录孩子第一次观察夜空的发现。","spec":"图文手册 · 1册","shipping":"实物配送","gallery":[]}',3900,2),
('rainbow-blocks','彩虹积木','toy',1,'PHYSICAL','art:rainbow','{"age":"3岁以上","description":"用七色拱形积木搭桥、排序和认识颜色。","spec":"木质拱形 · 1套","shipping":"实物配送","gallery":[]}',3900,3);
INSERT INTO mall_offer(product_id,mode,points,cents,stock) VALUES
('forest-book','POINTS',600,0,0),('star-guide','MIXED',300,1200,0),('star-guide','CASH',0,3900,0),
('rainbow-blocks','CASH',0,3900,0);
CREATE TABLE mall_epoch (id tinyint PRIMARY KEY, launched_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)) ENGINE=InnoDB;
INSERT INTO mall_epoch(id) VALUES(1);
CREATE TABLE mall_reward_source (event_key varchar(120) PRIMARY KEY,user_id bigint NOT NULL) ENGINE=InnoDB;
CREATE TABLE mall_mobile_ticket (digest char(64) PRIMARY KEY,user_id bigint NOT NULL,token_hash char(64) NOT NULL,
  expires_at datetime(3) NOT NULL,KEY mall_ticket_expiry(expires_at)) ENGINE=InnoDB;
CREATE TABLE mall_mobile_session (digest char(64) PRIMARY KEY,user_id bigint NOT NULL,token_hash char(64) NOT NULL,
  expires_at datetime(3) NOT NULL,KEY mall_session_expiry(expires_at)) ENGINE=InnoDB;
CREATE TABLE mall_refund_work (id varchar(32) PRIMARY KEY, order_id varchar(32) NOT NULL, cents int NOT NULL,
  reason varchar(40) NOT NULL, status varchar(20) NOT NULL DEFAULT 'PENDING', updated_at datetime(3) DEFAULT CURRENT_TIMESTAMP(3),
  KEY mall_refund_due(status,updated_at)) ENGINE=InnoDB;
ALTER TABLE mall_order ADD COLUMN next_query datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), ADD KEY mall_pay_reconcile(status,next_query);
