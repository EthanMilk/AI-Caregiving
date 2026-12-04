-- Keep the original order lines, balances and encrypted historical records intact.
UPDATE mall_product SET published=0, archived=1 WHERE kind<>'DIGITAL';
UPDATE mall_offer o JOIN mall_product p ON p.id=o.product_id
SET o.enabled=0 WHERE p.kind<>'DIGITAL';
UPDATE mall_product SET details=JSON_REMOVE(details,'$.shipping') WHERE kind='DIGITAL';
UPDATE mall_config SET data=JSON_REMOVE(data,'$.freight','$.freeAt') WHERE kind='RULE' AND id='wallet';
UPDATE mall_config SET enabled=0 WHERE kind='PROMO' AND JSON_UNQUOTE(data->'$.type')='FREE_SHIP';
UPDATE mall_config c JOIN mall_product p ON JSON_UNQUOTE(c.data->'$.target')=CONCAT('product:',p.id)
SET c.enabled=0 WHERE c.kind='BANNER' AND p.kind<>'DIGITAL';
UPDATE mall_config c JOIN mall_product p ON JSON_UNQUOTE(c.data->'$.target')=CONCAT('product:',p.id)
SET c.data=JSON_REMOVE(c.data,'$.target') WHERE c.kind='CATEGORY' AND p.kind<>'DIGITAL';
UPDATE mall_config c JOIN mall_product p ON JSON_UNQUOTE(c.data->'$.product')=p.id
SET c.enabled=0 WHERE c.kind='PROMO' AND p.kind<>'DIGITAL';
UPDATE mall_config SET data=JSON_SET(data,'$.body','积分可兑换虚拟商品。兑换或付款成功后，可在订单详情打开已购内容、联系客服或申请售后。')
WHERE kind='HELP' AND id='help'
  AND JSON_UNQUOTE(data->'$.body')='积分可用于兑换知识商品。商品页列出可用的购买方式，订单中可查询物流、联系客户服务及申请售后。';
UPDATE mall_config SET title='益智活动' WHERE kind='CATEGORY' AND id='toy' AND title='益智教具';
UPDATE mall_config SET title='彩虹益智活动', data=JSON_SET(data,'$.action','看看活动')
WHERE kind='BANNER' AND id='rainbow' AND title='动手玩出彩虹' AND JSON_UNQUOTE(data->'$.action')='看看教具';

-- New IDs keep historical purchases and bookmarks distinct. Operators supply a delivery link
-- and confirm inventory before publishing any of these digital catalog templates.
SELECT COUNT(IF(id='forest-ebook',1,NULL))=0, COUNT(IF(id='star-ebook',1,NULL))=0,
       COUNT(IF(id='rainbow-activity',1,NULL))=0
INTO @new_forest_ebook,@new_star_ebook,@new_rainbow_activity
FROM mall_product WHERE id IN ('forest-ebook','star-ebook','rainbow-activity');
INSERT IGNORE INTO mall_product(id,title,category,published,kind,cover,details,original_cents,rank_no) VALUES
('forest-ebook','小狐狸的森林 · 电子绘本','picture',0,'DIGITAL','art:fox','{"age":"3–6岁","description":"跟着小狐狸探索四季的森林。","spec":"电子绘本","gallery":[]}',2900,1),
('star-ebook','星空观察 · 电子手册','science',0,'DIGITAL','art:star','{"age":"6–9岁","description":"通过观察和记录认识月亮与星座。","spec":"电子手册","gallery":[]}',3900,2),
('rainbow-activity','彩虹排序 · 数字活动卡','toy',0,'DIGITAL','art:rainbow','{"age":"3岁以上","description":"在亲子活动中认识颜色与排列顺序。","spec":"电子活动卡","gallery":[]}',3900,3);
INSERT IGNORE INTO mall_offer(product_id,mode,points,cents,stock)
SELECT p.id,t.mode,t.points,t.cents,0 FROM mall_product p JOIN (
  SELECT 'forest-ebook' AS id,'POINTS' AS mode,600 AS points,0 AS cents,@new_forest_ebook AS new_sample
  UNION ALL SELECT 'star-ebook','MIXED',300,1200,@new_star_ebook
  UNION ALL SELECT 'star-ebook','CASH',0,3900,@new_star_ebook
  UNION ALL SELECT 'rainbow-activity','CASH',0,3900,@new_rainbow_activity
) t ON t.id=p.id
WHERE t.new_sample=1 AND p.kind='DIGITAL' AND p.published=0 AND p.archived=0;
