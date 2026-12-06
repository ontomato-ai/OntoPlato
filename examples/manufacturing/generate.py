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
 LABEL[n]=label; DESC[n]=desc; S[n]=[('id','varchar','Unique ID','Unique object identifier')]+cols; D[n]=[]
def add(n,**kw): D[n].append(kw); return kw
def col(n,t,l,d=None):return (n,t,l,d or l)
def day(d): return d.isoformat()
def money(v):return round(v,2)
table('plant','Plant','Fictional plants and their regions.', [col('name','varchar','Plant name'),col('region','varchar','Region')])
table('customer','Customer','Fictional business customers; no real personal information.', [col('name','varchar','Customer name'),col('region','varchar','Region'),col('industry','varchar','Industry'),col('tier','varchar','Customer tier')])
table('supplier','Supplier','Fictional suppliers. Risk ratings are illustrative and do not describe real businesses.',[col('name','varchar','Supplier name'),col('region','varchar','Region'),col('risk_level','varchar','Risk level')])
table('product','Product','Finished products. List prices and standard costs are in CNY per unit. A single primary supplier per product simplifies the demo.',[col('name','varchar','Product name'),col('family','varchar','Product family'),col('supplier_id','varchar','Primary supplier ID'),col('list_price','double','List price','CNY per unit'),col('standard_cost','double','Standard unit cost','CNY per unit')])
table('sales_order','Sales Order','Fictional orders from 2026-01-01 through 2026-12-06. Canceled orders are excluded from valid order totals. Amounts are in CNY excluding tax. Delivered order value is a management measure for this demo, not recognized accounting revenue.',[col('customer_id','varchar','Customer ID'),col('plant_id','varchar','Fulfillment plant ID'),col('order_date','date','Order date'),col('order_month','varchar','Order month','YYYY-MM; December includes only the first six days and is not comparable to complete months'),col('promised_date','date','Promised delivery date'),col('delivered_date','date','Actual delivery date','NULL for undelivered or canceled orders'),col('status','varchar','Order status','Delivered, In Production, Awaiting Scheduling, Canceled'),col('amount','double','Net order value','CNY excluding tax; sum of order line net_amount'),col('cost_amount','double','Order cost','CNY; sum of order line cost_amount'),col('gross_profit','double','Order gross profit','amount - cost_amount; exclude canceled orders from valid order measures'),col('delay_days','int','Delay days','Delivered: max(actual - promised, 0); undelivered: max(snapshot - promised, 0); canceled: NULL'),col('delay_reason','varchar','Recorded delay reason','Illustrative record; correlation alone does not establish real-world causation')])
table('order_line','Order Line','Order line facts linking orders and products. Aggregate by order before counting orders to avoid join fan-out.',[col('order_id','varchar','Order ID'),col('product_id','varchar','Product ID'),col('quantity','int','Order quantity','Units'),col('unit_price','double','Unit price before discount','CNY per unit'),col('discount_rate','double','Discount rate','From 0 to 1; 0.20 means a 20% discount'),col('net_amount','double','Line net value','quantity * unit_price * (1 - discount_rate), CNY'),col('cost_amount','double','Line cost','quantity * standard unit cost, CNY'),col('gross_profit','double','Line gross profit','net_amount - cost_amount, CNY')])
table('purchase_receipt','Purchase Receipt','Planned and actual purchase receipts for assessing supplier delivery performance.',[col('supplier_id','varchar','Supplier ID'),col('product_id','varchar','Product ID'),col('plant_id','varchar','Receiving plant ID'),col('promised_date','date','Promised receipt date'),col('received_date','date','Actual receipt date','NULL before receipt'),col('quantity','int','Purchase quantity','Units'),col('delay_days','int','Receipt delay days','Received: max(actual - promised, 0); in transit: max(snapshot - promised, 0)'),col('status','varchar','Receipt status','Received, In Transit')])
table('inventory','Inventory Snapshot','Plant-product inventory snapshot as of 2026-12-06. Available stock equals on-hand minus reserved stock. This is a point-in-time snapshot, not inventory history.',[col('plant_id','varchar','Plant ID'),col('product_id','varchar','Product ID'),col('snapshot_date','date','Snapshot date'),col('on_hand','int','On-hand quantity','Units'),col('reserved','int','Reserved quantity','Units; no greater than on-hand stock'),col('available','int','Available quantity','on_hand - reserved, units'),col('safety_stock','int','Safety stock','Units'),col('backlog_qty','int','Open order demand','Sum of quantities on In Production and Awaiting Scheduling order lines, units')])
table('device','Equipment','Fictional equipment register; statuses reflect the 2026-12-06 snapshot.',[col('name','varchar','Equipment name'),col('plant_id','varchar','Plant ID'),col('family','varchar','Equipment type'),col('status','varchar','Equipment status','Running, Under Maintenance'),col('installed_date','date','Commissioned date')])
table('device_alert','Equipment Alert','Equipment alert events. Repeated alerts do not represent distinct devices. Count recorded downtime at work order level to avoid duplication.',[col('device_id','varchar','Equipment ID'),col('occurred_at','timestamp','Occurred at','Local business time, UTC+8'),col('alert_type','varchar','Alert type'),col('severity','varchar','Severity','High, Medium, Low'),col('status','varchar','Alert status','Closed, In Progress, Open'),col('detail','text','Alert description')])
table('work_order','Maintenance Work Order','Each work order links to one alert. downtime_hours records downtime already observed, including on open work orders; it does not predict future downtime.',[col('alert_id','varchar','Alert ID'),col('device_id','varchar','Equipment ID'),col('opened_date','date','Opened date'),col('closed_date','date','Closed date','NULL for open work orders'),col('status','varchar','Work order status','Completed, In Progress, Awaiting Assignment'),col('priority','varchar','Priority'),col('downtime_hours','double','Recorded downtime hours'),col('root_cause','varchar','Recorded root cause','Pending Confirmation for open work orders; illustrative record'),col('resolution','text','Resolution notes')])
regions=['East','South','North','West']
for i in range(3):add('plant',id=f'F{i+1:02}',name=['ClearPeak Plant 1','ClearPeak Plant 2','ClearPeak Plant 3'][i],region=regions[i])
for i in range(48):add('customer',id=f'C{i+1:03}',name=f'{["Starlake","GreenIsle","Riverbrook","Cloudridge"][i%4]} Demo Customer {i+1:02}',region=regions[i%4],industry=['Industrial Automation','Renewable Energy','Logistics Equipment'][i%3],tier=['A','B','C'][i%3])
for i in range(8):add('supplier',id=f'S{i+1:02}',name=f'{["FarCedar","CloudForge","BlueShore","CedarRiver","GreenPeak","ClearSky","BrightSpring","Starstone"][i]} Demo Supplier',region=regions[i%4],risk_level='High' if i==1 else ('Medium' if i==4 else 'Low'))
for i in range(24):
 price=[800,1600,2800,4200][i%4];add('product',id=f'P{i+1:03}',name=f'{["Precision Controller","Servo Drive","Industrial Sensor"][i%3]}-{i+1:02}',family=['Control Systems','Drive Systems','Sensor Systems'][i%3],supplier_id=f'S{i%8+1:02}',list_price=price,standard_cost=money(price*R.uniform(.59,.66)))
for month in range(1,13):
 count=150+month*7 if month<12 else 45
 for j in range(count):
  date=dt.date(2026,month,R.randint(1,6 if month==12 else 28)); oid=f'O{len(D["sales_order"])+1:05}'
  east=(month>=9 and R.random()<.62); cs=R.choice([c for c in D['customer'] if c['region']=='East']) if east else R.choice(D['customer']); plant=R.choice(D['plant'])
  lines=[]
  for p in R.sample(D['product'],R.randint(1,4)):
   q=R.randint(5,65); disc=R.uniform(.02,.08)+(R.uniform(.10,.16) if cs['region']=='East' and month>=9 else 0); disc=round(disc,3); net=money(q*p['list_price']*(1-disc)); cost=money(q*p['standard_cost']); lines.append(add('order_line',id=f'L{len(D["order_line"])+1:06}',order_id=oid,product_id=p['id'],quantity=q,unit_price=p['list_price'],discount_rate=disc,net_amount=net,cost_amount=cost,gross_profit=money(net-cost)))
  supply=month>=9 and any(next(p for p in D['product'] if p['id']==l['product_id'])['supplier_id']=='S02' for l in lines)
  promised=date+dt.timedelta(days=R.randint(7,18)); lag=R.randint(8,20) if supply else R.choice([-2,-1,0,0,0,1,2,4]); actual=promised+dt.timedelta(days=lag)
  canceled=R.random()<.035; delivered=not canceled and actual<=ASOF; status='Canceled' if canceled else ('Delivered' if delivered else ('In Production' if R.random()<.7 else 'Awaiting Scheduling'))
  delay=None if canceled else max(0,((actual if delivered else ASOF)-promised).days)
  amount=money(sum(l['net_amount'] for l in lines));cost=money(sum(l['cost_amount'] for l in lines))
  add('sales_order',id=oid,customer_id=cs['id'],plant_id=plant['id'],order_date=day(date),order_month=f'2026-{month:02}',promised_date=day(promised),delivered_date=day(actual) if delivered else None,status=status,amount=amount,cost_amount=cost,gross_profit=money(amount-cost),delay_days=delay,delay_reason='Late Supplier Delivery' if delay and supply else ('Scheduling Congestion' if delay else None))
for month in range(1,13):
 for p in D['product']:
  date=dt.date(2026,month,R.randint(1,6 if month==12 else 24)); lag=R.randint(7,18) if p['supplier_id']=='S02' and month>=9 else R.choice([-1,0,0,0,1,2]); actual=date+dt.timedelta(days=lag)
  add('purchase_receipt',id=f'R{len(D["purchase_receipt"])+1:04}',supplier_id=p['supplier_id'],product_id=p['id'],plant_id=R.choice(D['plant'])['id'],promised_date=day(date),received_date=day(actual) if actual<=ASOF else None,quantity=R.randint(100,700),delay_days=max(0,((actual if actual<=ASOF else ASOF)-date).days),status='Received' if actual<=ASOF else 'In Transit')
backlog=Counter(); om={o['id']:o for o in D['sales_order']}
for l in D['order_line']:
 o=om[l['order_id']]
 if o['status'] in ['Awaiting Scheduling','In Production']:backlog[o['plant_id'],l['product_id']]+=l['quantity']
for f in D['plant']:
 for p in D['product']:
  on=R.randint(12,40) if p['supplier_id']=='S02' else R.randint(90,500); reserved=R.randint(0,on);add('inventory',id=f'I{len(D["inventory"])+1:03}',plant_id=f['id'],product_id=p['id'],snapshot_date=day(ASOF),on_hand=on,reserved=reserved,available=on-reserved,safety_stock=80,backlog_qty=backlog[f['id'],p['id']])
for i in range(36):add('device',id=f'D{i+1:03}',name=f'{["CNC Machining Center","Heat Treatment Furnace","Assembly Cell"][i%3]}-{i+1:02}',plant_id=f'F{i//12+1:02}',family=['CNC Machining','Heat Treatment','Automated Assembly'][i%3],status='Under Maintenance' if i in [13,16] else 'Running',installed_date=f'{2020+i%5}-03-01')
for i in range(240):
 hot=i>=120 and R.random()<.65;dev=D['device'][R.choice([13,16,19])] if hot else R.choice(D['device']); date=dt.date(2026,R.randint(9,11) if hot else R.randint(1,12),1)+dt.timedelta(days=R.randint(0,27));date=min(date,ASOF)
 typ='High Temperature' if hot else R.choice(['Abnormal Vibration','High Temperature','Communication Loss','Lubrication Reminder']); severity='High' if hot else R.choice(['High','Medium','Low']); closed=date<dt.date(2026,11,20) or R.random()<.45;status='Closed' if closed else R.choice(['In Progress','Open']);aid=f'A{i+1:04}'
 add('device_alert',id=aid,device_id=dev['id'],occurred_at=day(date)+' 10:30:00',alert_type=typ,severity=severity,status=status,detail='Temperature exceeds the demo threshold; inspect the cooling circuit' if hot else 'Illustrative alert from routine condition monitoring')
 if severity!='Low':
  close=min(ASOF,date+dt.timedelta(days=R.randint(1,4))) if closed else None
  add('work_order',id=f'W{len(D["work_order"])+1:04}',alert_id=aid,device_id=dev['id'],opened_date=day(date),closed_date=day(close) if close else None,status='Completed' if closed else ('In Progress' if status=='In Progress' else 'Awaiting Assignment'),priority='P1' if severity=='High' else 'P2',downtime_hours=round(R.uniform(3,12) if hot else R.uniform(0,3),1),root_cause=('Cooling Circuit Fouling' if hot else 'Component Wear') if closed else 'Pending Confirmation',resolution=('Cleaned cooling circuit and retested' if hot else 'Inspected, replaced components, and retested') if closed else 'Awaiting inspection or corrective action')
relations={}
def rel(a,v,b,key,desc):relations[f'{a}_{v}_{b}']={'fromClass':a,'toClass':b,'type':'fk','fromField':key,'toField':'id','desc':desc}
for a,v,b,k,d in [('sales_order','serves','customer','customer_id','Serves'),('sales_order','belongs_to','plant','plant_id','Belongs to'),('order_line','belongs_to','sales_order','order_id','Belongs to'),('order_line','orders','product','product_id','Orders'),('product','sourced_from','supplier','supplier_id','Sourced from'),('purchase_receipt','received_from','supplier','supplier_id','Received from'),('purchase_receipt','contains','product','product_id','Contains'),('purchase_receipt','arrives_at','plant','plant_id','Arrives at'),('inventory','belongs_to','plant','plant_id','Belongs to'),('inventory','stocks','product','product_id','Stocks'),('device','belongs_to','plant','plant_id','Belongs to'),('device_alert','monitors','device','device_id','Monitors'),('work_order','resolves','device_alert','alert_id','Resolves'),('work_order','maintains','device','device_id','Maintains')]:rel(a,v,b,k,d)
model={'datasetDesc':'ClearPeak Manufacturing demo. All records are fictional and generated from fixed seed 20261206. Snapshot: 2026-12-06; orders cover January 1 through December 6, 2026. December is incomplete. Amounts are in CNY excluding tax and quantities in units. Valid order totals exclude canceled orders. Delivered order value is a management measure, not recognized revenue. Deduplicate orders after joining their lines. Inventory is a single-day snapshot. Supplier deliveries, order delays, and maintenance records support investigation but correlation does not prove causation. Aggregate gross margin is total gross profit divided by total valid net order value, never an average of row-level margins. One primary supplier per product simplifies the model.','classList':list(S),'classDefs':[{'name':n,'showName':LABEL[n],'desc':DESC[n],'attrs':[{'name':k,'showName':l,'desc':d,'type':t,'enable':True,'primaryKey':k=='id','bizzKey':k in ['id','name']} for k,t,l,d in cols]} for n,cols in S.items()],'relationshipDefs':relations}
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
valid=[o for o in D['sales_order'] if o['status']!='Canceled']; delivered=[o for o in valid if o['status']=='Delivered'];monthly=[];customers={c['id']:c for c in D['customer']}
for m in ['2026-08','2026-09','2026-10','2026-11']:
 for region in regions:
  orders=[o for o in valid if o['order_month']==m and customers[o['customer_id']]['region']==region];amount=money(sum(o['amount'] for o in orders));gp=money(sum(o['gross_profit'] for o in orders));monthly.append({'month':m,'region':region,'order_count':len(orders),'amount':amount,'gross_profit':gp,'gross_margin':round(gp/amount,4) if amount else None})
expected={'snapshot_date':day(ASOF),'counts':{n:len(v) for n,v in D.items()},'relationship_count':len(relations),'valid_order_count':len(valid),'canceled_order_count':len(D['sales_order'])-len(valid),'valid_order_amount':money(sum(o['amount'] for o in valid)),'valid_order_gross_profit':money(sum(o['gross_profit'] for o in valid)),'delivered_order_count':len(delivered),'delivered_late_count':sum(o['delay_days']>0 for o in delivered),'monthly_regions':monthly,'low_stock_count':sum(i['available']<i['safety_stock'] for i in D['inventory']),'alert_count':len(D['device_alert']),'work_order_downtime_hours':round(sum(w['downtime_hours'] for w in D['work_order']),1)}
(ROOT/'expected-results.json').write_text(json.dumps(expected,ensure_ascii=False,indent=2));print(json.dumps(expected,ensure_ascii=False))
