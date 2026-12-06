import argparse, json, random, datetime as dt, pathlib
from collections import Counter
from decimal import Decimal
parser = argparse.ArgumentParser(description="Generate fictional manufacturing data without external dependencies.")
parser.add_argument("--output", type=pathlib.Path, required=True)
args = parser.parse_args()
ROOT = args.output.resolve()
ROOT.mkdir(parents=True, exist_ok=True)
R=random.Random(20261206); ASOF=dt.date(2026,12,6)
D={}; S={}; LABEL={}; DESC={}
def table(n,label,desc,cols):
 LABEL[n]=label; DESC[n]=desc; S[n]=[('id','varchar','唯一ID','对象唯一标识')]+cols; D[n]=[]
def add(n,**kw): D[n].append(kw); return kw
def col(n,t,l,d=None):return (n,t,l,d or l)
def day(d): return d.isoformat()
def money(v):return round(v,2)
table('plant','工厂','虚构工厂及地区。', [col('name','varchar','工厂名称'),col('region','varchar','地区')])
table('customer','客户','虚构企业客户，无真实个人资料。', [col('name','varchar','客户名称'),col('region','varchar','地区'),col('industry','varchar','行业'),col('tier','varchar','客户等级')])
table('supplier','供应商','虚构供应商。评级为演示设定，不代表现实企业。',[col('name','varchar','供应商名称'),col('region','varchar','地区'),col('risk_level','varchar','风险等级')])
table('product','产品','制造企业销售的成品；标准价与标准成本单位为人民币元/件。单一主供应商为演示简化。',[col('name','varchar','产品名称'),col('family','varchar','产品系列'),col('supplier_id','varchar','主供应商ID'),col('list_price','double','标准单价','人民币元/件'),col('standard_cost','double','标准单位成本','人民币元/件')])
table('sales_order','销售订单','2026-01-01至2026-12-06的虚构订单。取消订单不计有效订单额。订单金额为未税人民币元；已交付收入只是演示管理口径，不是会计确认收入。',[col('customer_id','varchar','客户ID'),col('plant_id','varchar','供货工厂ID'),col('order_date','date','下单日期'),col('order_month','varchar','下单月份','YYYY-MM；12月仅截至6日，不能与完整月直接比较'),col('promised_date','date','承诺交付日期'),col('delivered_date','date','实际交付日期','未交付或取消为NULL'),col('status','varchar','订单状态','已交付、生产中、待排产、已取消'),col('amount','double','订单净额','未税人民币元，等于订单行net_amount之和'),col('cost_amount','double','订单成本','人民币元，等于订单行cost_amount之和'),col('gross_profit','double','订单毛利','amount-cost_amount；有效订单口径需排除取消'),col('delay_days','int','延期天数','已交付=max(实际-承诺,0)；未交付=max(快照日-承诺,0)；取消为NULL'),col('delay_reason','varchar','延期记录原因','演示记录；不能仅凭相关性推断现实因果')])
table('order_line','订单明细','订单与产品的行粒度事实。先按订单聚合再统计订单数，避免连接倍增。',[col('order_id','varchar','订单ID'),col('product_id','varchar','产品ID'),col('quantity','int','订购数量','件'),col('unit_price','double','折前单价','人民币元/件'),col('discount_rate','double','折扣比例','0至1；0.20代表优惠20%'),col('net_amount','double','行净额','quantity*unit_price*(1-discount_rate)，人民币元'),col('cost_amount','double','行成本','quantity*标准单位成本，人民币元'),col('gross_profit','double','行毛利','net_amount-cost_amount，人民币元')])
table('purchase_receipt','采购到货','采购到货计划与实际；用于核对供应商交付表现。',[col('supplier_id','varchar','供应商ID'),col('product_id','varchar','产品ID'),col('plant_id','varchar','收货工厂ID'),col('promised_date','date','约定到货日期'),col('received_date','date','实际到货日期','未到货为NULL'),col('quantity','int','采购数量','件'),col('delay_days','int','到货延期天数','已到货=max(实际-约定,0)，未到货=max(快照日-约定,0)'),col('status','varchar','到货状态','已到货、运输中')])
table('inventory','库存快照','2026-12-06工厂-产品快照。可用库存=现存-已预留；库存覆盖仅是当前快照，不是历史库存。',[col('plant_id','varchar','工厂ID'),col('product_id','varchar','产品ID'),col('snapshot_date','date','快照日期'),col('on_hand','int','现存数量','件'),col('reserved','int','已预留数量','件；不超过现存量'),col('available','int','可用数量','on_hand-reserved，件'),col('safety_stock','int','安全库存','件'),col('backlog_qty','int','未交订单需求','生产中与待排产订单行数量之和，件')])
table('device','生产设备','虚构设备台账；状态为2026-12-06快照。',[col('name','varchar','设备名称'),col('plant_id','varchar','工厂ID'),col('family','varchar','设备类型'),col('status','varchar','设备状态','运行、维护'),col('installed_date','date','投产日期')])
table('device_alert','设备告警','设备告警事件。重复告警不等于不同设备数量；停机时长在工单统计避免重复。',[col('device_id','varchar','设备ID'),col('occurred_at','timestamp','发生时间','本地业务时间UTC+8'),col('alert_type','varchar','告警类型'),col('severity','varchar','严重程度','高、中、低'),col('status','varchar','告警状态','已关闭、处理中、待处理'),col('detail','text','告警描述')])
table('work_order','维修工单','每张工单关联一个告警。downtime_hours为实际已记录停机小时，未完结也可有已发生时长；不代表未来预计停机。',[col('alert_id','varchar','告警ID'),col('device_id','varchar','设备ID'),col('opened_date','date','开单日期'),col('closed_date','date','结单日期','未完结为NULL'),col('status','varchar','工单状态','已完成、处理中、待派单'),col('priority','varchar','优先级'),col('downtime_hours','double','已记录停机小时'),col('root_cause','varchar','检修记录原因','未结案为待确认；演示记录'),col('resolution','text','处理记录')])
regions=['华东','华南','华北','西部']
for i in range(3):add('plant',id=f'F{i+1:02}',name=['澄岳一厂','澄岳二厂','澄岳三厂'][i],region=regions[i])
for i in range(48):add('customer',id=f'C{i+1:03}',name=f'{["星澜","青屿","沐川","云岑"][i%4]}演示客户{i+1:02}',region=regions[i%4],industry=['工业自动化','新能源','物流装备'][i%3],tier=['A','B','C'][i%3])
for i in range(8):add('supplier',id=f'S{i+1:02}',name=f'{["远杉","云铸","蓝汀","杉河","青峦","澄空","霁源","星砾"][i]}演示供应商',region=regions[i%4],risk_level='高' if i==1 else ('中' if i==4 else '低'))
for i in range(24):
 price=[800,1600,2800,4200][i%4];add('product',id=f'P{i+1:03}',name=f'{["精密控制器","伺服驱动器","工业传感器"][i%3]}-{i+1:02}',family=['控制系统','驱动系统','传感系统'][i%3],supplier_id=f'S{i%8+1:02}',list_price=price,standard_cost=money(price*R.uniform(.59,.66)))
for month in range(1,13):
 count=150+month*7 if month<12 else 45
 for j in range(count):
  date=dt.date(2026,month,R.randint(1,6 if month==12 else 28)); oid=f'O{len(D["sales_order"])+1:05}'
  east=(month>=9 and R.random()<.62); cs=R.choice([c for c in D['customer'] if c['region']=='华东']) if east else R.choice(D['customer']); plant=R.choice(D['plant'])
  lines=[]
  for p in R.sample(D['product'],R.randint(1,4)):
   q=R.randint(5,65); disc=R.uniform(.02,.08)+(R.uniform(.10,.16) if cs['region']=='华东' and month>=9 else 0); disc=round(disc,3); net=money(q*p['list_price']*(1-disc)); cost=money(q*p['standard_cost']); lines.append(add('order_line',id=f'L{len(D["order_line"])+1:06}',order_id=oid,product_id=p['id'],quantity=q,unit_price=p['list_price'],discount_rate=disc,net_amount=net,cost_amount=cost,gross_profit=money(net-cost)))
  supply=month>=9 and any(next(p for p in D['product'] if p['id']==l['product_id'])['supplier_id']=='S02' for l in lines)
  promised=date+dt.timedelta(days=R.randint(7,18)); lag=R.randint(8,20) if supply else R.choice([-2,-1,0,0,0,1,2,4]); actual=promised+dt.timedelta(days=lag)
  canceled=R.random()<.035; delivered=not canceled and actual<=ASOF; status='已取消' if canceled else ('已交付' if delivered else ('生产中' if R.random()<.7 else '待排产'))
  delay=None if canceled else max(0,((actual if delivered else ASOF)-promised).days)
  amount=money(sum(l['net_amount'] for l in lines));cost=money(sum(l['cost_amount'] for l in lines))
  add('sales_order',id=oid,customer_id=cs['id'],plant_id=plant['id'],order_date=day(date),order_month=f'2026-{month:02}',promised_date=day(promised),delivered_date=day(actual) if delivered else None,status=status,amount=amount,cost_amount=cost,gross_profit=money(amount-cost),delay_days=delay,delay_reason='供应商迟交' if delay and supply else ('排产拥堵' if delay else None))
for month in range(1,13):
 for p in D['product']:
  date=dt.date(2026,month,R.randint(1,6 if month==12 else 24)); lag=R.randint(7,18) if p['supplier_id']=='S02' and month>=9 else R.choice([-1,0,0,0,1,2]); actual=date+dt.timedelta(days=lag)
  add('purchase_receipt',id=f'R{len(D["purchase_receipt"])+1:04}',supplier_id=p['supplier_id'],product_id=p['id'],plant_id=R.choice(D['plant'])['id'],promised_date=day(date),received_date=day(actual) if actual<=ASOF else None,quantity=R.randint(100,700),delay_days=max(0,((actual if actual<=ASOF else ASOF)-date).days),status='已到货' if actual<=ASOF else '运输中')
backlog=Counter(); om={o['id']:o for o in D['sales_order']}
for l in D['order_line']:
 o=om[l['order_id']]
 if o['status'] in ['待排产','生产中']:backlog[o['plant_id'],l['product_id']]+=l['quantity']
for f in D['plant']:
 for p in D['product']:
  on=R.randint(12,40) if p['supplier_id']=='S02' else R.randint(90,500); reserved=R.randint(0,on);add('inventory',id=f'I{len(D["inventory"])+1:03}',plant_id=f['id'],product_id=p['id'],snapshot_date=day(ASOF),on_hand=on,reserved=reserved,available=on-reserved,safety_stock=80,backlog_qty=backlog[f['id'],p['id']])
for i in range(36):add('device',id=f'D{i+1:03}',name=f'{["数控中心","热处理炉","装配单元"][i%3]}-{i+1:02}',plant_id=f'F{i//12+1:02}',family=['数控加工','热处理','自动装配'][i%3],status='维护' if i in [13,16] else '运行',installed_date=f'{2020+i%5}-03-01')
for i in range(240):
 hot=i>=120 and R.random()<.65;dev=D['device'][R.choice([13,16,19])] if hot else R.choice(D['device']); date=dt.date(2026,R.randint(9,11) if hot else R.randint(1,12),1)+dt.timedelta(days=R.randint(0,27));date=min(date,ASOF)
 typ='温度过高' if hot else R.choice(['振动异常','温度过高','通讯中断','润滑提醒']); severity='高' if hot else R.choice(['高','中','低']); closed=date<dt.date(2026,11,20) or R.random()<.45;status='已关闭' if closed else R.choice(['处理中','待处理']);aid=f'A{i+1:04}'
 add('device_alert',id=aid,device_id=dev['id'],occurred_at=day(date)+' 10:30:00',alert_type=typ,severity=severity,status=status,detail='温度超过演示阈值，检查冷却回路' if hot else '例行状态监测触发演示告警')
 if severity!='低':
  close=min(ASOF,date+dt.timedelta(days=R.randint(1,4))) if closed else None
  add('work_order',id=f'W{len(D["work_order"])+1:04}',alert_id=aid,device_id=dev['id'],opened_date=day(date),closed_date=day(close) if close else None,status='已完成' if closed else ('处理中' if status=='处理中' else '待派单'),priority='P1' if severity=='高' else 'P2',downtime_hours=round(R.uniform(3,12) if hot else R.uniform(0,3),1),root_cause=('冷却回路积垢' if hot else '部件磨损') if closed else '待确认',resolution=('清洗冷却回路并复测' if hot else '检修更换并复测') if closed else '等待检查或处置')
relations={}
def rel(a,v,b,key,desc):relations[f'{a}_{v}_{b}']={'fromClass':a,'toClass':b,'type':'fk','fromField':key,'toField':'id','desc':desc}
for a,v,b,k,d in [('sales_order','serves','customer','customer_id','服务'),('sales_order','belongs_to','plant','plant_id','属于'),('order_line','belongs_to','sales_order','order_id','属于'),('order_line','orders','product','product_id','订购'),('product','sourced_from','supplier','supplier_id','选择主供应商'),('purchase_receipt','received_from','supplier','supplier_id','接收供货'),('purchase_receipt','contains','product','product_id','包含'),('purchase_receipt','arrives_at','plant','plant_id','到达'),('inventory','belongs_to','plant','plant_id','属于'),('inventory','stocks','product','product_id','储存'),('device','belongs_to','plant','plant_id','属于'),('device_alert','monitors','device','device_id','监测'),('work_order','resolves','device_alert','alert_id','处理'),('work_order','maintains','device','device_id','维护')]:rel(a,v,b,k,d)
model={'datasetDesc':'澄岳制造经营演示：全部记录为固定种子生成的虚构数据，快照日2026-12-06，覆盖2026年1月至12月6日。12月是不完整月份。金额人民币元、数量件；订单净额排除已取消，已交付收入仅为管理演示口径。订单与明细一对多，连接后按订单ID去重；库存为单日快照。供应商交付、订单延期与设备维修记录可交叉追溯，相关性不能自动证明因果。毛利率=有效订单毛利合计/有效订单净额合计，不能简单平均行毛利率。全部产品单一主供应商为简化。','classList':list(S),'classDefs':[{'name':n,'showName':LABEL[n],'desc':DESC[n],'attrs':[{'name':k,'showName':l,'desc':d,'type':t,'enable':True,'primaryKey':k=='id','bizzKey':k in ['id','name']} for k,t,l,d in cols]} for n,cols in S.items()],'relationshipDefs':relations}
(ROOT/'ontomap.json').write_text(json.dumps(model,ensure_ascii=False,indent=2))
(ROOT/'data.json').write_text(json.dumps(D,ensure_ascii=False,indent=2))
def literal(v):
 if v is None:return 'NULL'
 if isinstance(v,(int,float)):return str(v)
 return "'"+str(v).replace("'","''")+"'"
pgtype={'varchar':'varchar','text':'text','int':'integer','double':'numeric(18,3)','date':'date','timestamp':'timestamp'}
sql=['BEGIN;']
for n,cols in S.items():
 sql.append('CREATE TABLE '+n+' ('+', '.join(k+' '+pgtype[t]+(' PRIMARY KEY' if k=='id' else '') for k,t,l,d in cols)+');')
 for start in range(0,len(D[n]),200):
  sql.append('INSERT INTO '+n+' ('+','.join(k for k,*_ in cols)+') VALUES '+',\n'.join('('+','.join(literal(row.get(k)) for k,*_ in cols)+')' for row in D[n][start:start+200])+';')
for key,r in relations.items():
 sql.append(f"ALTER TABLE {r['fromClass']} ADD CONSTRAINT {key}_fk FOREIGN KEY ({r['fromField']}) REFERENCES {r['toClass']} (id);")
 sql.append(f"CREATE INDEX {key}_idx ON {r['fromClass']} ({r['fromField']});")
sql.append('COMMIT;');(ROOT/'dataset.sql').write_text('\n'.join(sql))
valid=[o for o in D['sales_order'] if o['status']!='已取消']; delivered=[o for o in valid if o['status']=='已交付'];monthly=[];customers={c['id']:c for c in D['customer']}
for m in ['2026-08','2026-09','2026-10','2026-11']:
 for region in regions:
  orders=[o for o in valid if o['order_month']==m and customers[o['customer_id']]['region']==region];amount=money(sum(o['amount'] for o in orders));gp=money(sum(o['gross_profit'] for o in orders));monthly.append({'month':m,'region':region,'order_count':len(orders),'amount':amount,'gross_profit':gp,'gross_margin':round(gp/amount,4) if amount else None})
expected={'snapshot_date':day(ASOF),'counts':{n:len(v) for n,v in D.items()},'relationship_count':len(relations),'valid_order_count':len(valid),'canceled_order_count':len(D['sales_order'])-len(valid),'valid_order_amount':money(sum(o['amount'] for o in valid)),'valid_order_gross_profit':money(sum(o['gross_profit'] for o in valid)),'delivered_order_count':len(delivered),'delivered_late_count':sum(o['delay_days']>0 for o in delivered),'monthly_regions':monthly,'low_stock_count':sum(i['available']<i['safety_stock'] for i in D['inventory']),'alert_count':len(D['device_alert']),'work_order_downtime_hours':round(sum(w['downtime_hours'] for w in D['work_order']),1)}
(ROOT/'expected-results.json').write_text(json.dumps(expected,ensure_ascii=False,indent=2));print(json.dumps(expected,ensure_ascii=False))
