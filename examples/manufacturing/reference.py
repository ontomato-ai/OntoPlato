"""Produce labelled reference outputs from the fixed sample, never a live platform run."""
import argparse
from collections import defaultdict
from decimal import Decimal
import importlib.util
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--data', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
data = json.loads((args.data / 'data.json').read_text())
orders = [r for r in data['sales_order'] if r['status'] != '已取消' and r['order_date'] < '2026-12-01']
amount = sum(Decimal(str(r['amount'])) for r in orders)
profit = sum(Decimal(str(r['gross_profit'])) for r in orders)
margin = profit / amount * 100
customers = {r['id']: r for r in data['customer']}
by_month = defaultdict(lambda: [Decimal(0), Decimal(0)])
for row in orders:
    values = by_month[row['order_month']]
    values[0] += Decimal(str(row['amount']))
    values[1] += Decimal(str(row['gross_profit']))
low = [r for r in data['inventory'] if r['available'] < r['safety_stock']]
work = [r for r in data['work_order'] if r['status'] != '已完成']
report = f'''# 制造经营参考报告

这是体验包附带的参考产物，来自固定种子生成的数据，不是用户现场问数的结果。

## 决策摘要

2026年1—11月有效订单 {len(orders):,} 单，净额 {amount:,.2f} 元，毛利 {profit:,.2f} 元，汇总毛利率 {margin:.2f}%。

库存快照中有 {len(low)} 个工厂—产品组合低于安全库存；未完成维修工单 {len(work)} 张。先核查库存与未交需求、供应商到货和设备工单，建议不构成因果证明。

## 月度趋势

| 月份 | 净额（元） | 毛利率 |
| --- | ---: | ---: |
'''
for month, (a, p) in sorted(by_month.items()):
    report += f'| {month} | {a:,.2f} | {p/a*100:.2f}% |\n'
report += '''
## 统计口径与限制

- 全部对象与记录均为虚构，快照日为2026-12-06；12月不属于完整月比较范围。
- 净额是未税人民币元、管理演示口径，不是财务确认收入；毛利率为总毛利除以总净额。
- 客户地区与供货工厂地区是不同维度，不能交叉作因果解释。
- 库存需求差额只是初筛，已预留量尚未与具体订单分配；不能直接称为实际缺货量。
- 告警数、设备数、工单数不能互相替代；工单停机小时可能重叠。

来源：[虚构业务数据](../data/data.json)，由体验包 generate.py 使用固定种子20261206生成。现场分析请使用平台正式数据集。
'''
(args.output / 'report.md').write_text(report, encoding='utf-8')
helper = Path(__file__).parent / 'assets/ooxml.py'
if not helper.exists():
    helper = Path(__file__).resolve().parents[2] / 'skills/zh/ontoplato-report/scripts/ooxml.py'
spec = importlib.util.spec_from_file_location('ooxml', helper)
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)
deck = o.Deck()
def page(title, shapes, kicker='体验包参考产物 · 非现场生成'):
    s=o.page_title(deck,title,kicker)+shapes
    o.footer(deck,s,'来源：固定种子20261206虚构数据；完整月口径2026年1—11月')
    deck.page(s)
def text(x,y,w,h,t,size=1400):
    return deck.text(x,y,w,h,[o.para([o.run(t,size)],lnspc=1.2)])
items=[('有效订单',f'{len(orders):,} 单'),('订单净额',f'{amount/100000000:.2f} 亿元'),('毛利',f'{profit/100000000:.2f} 亿元'),('毛利率',f'{margin:.2f}%')]
shapes=[text(.75,1.7,11.5,1,'从业务问题到可重复使用的指标、仪表盘与应用',1800)]
for i,(label,value) in enumerate(items):
    shapes.append(deck.shape(.75+i*3.05,3.25,2.85,1.35,fill=o.BLUE_SOFT))
    shapes += [text(.9+i*3.05,3.4,2.55,.35,label,1100),text(.9+i*3.05,3.95,2.55,.6,value,2050)]
page('制造经营示例',shapes)
page('月度净额趋势（万元）',o.bars(deck,.8,1.55,11.5,4.9,list(by_month),[float(v[0]/10000) for v in by_month.values()],''))
page('月度毛利率',o.bars(deck,.8,1.55,11.5,4.9,list(by_month),[round(float(v[1]/v[0]*100),2) for v in by_month.values()],'%'))
page('运营风险的检查起点',[
    text(.8,1.7,11.3,.8,f'低于安全库存：{len(low)} 个工厂—产品组合',2100),
    text(.8,2.9,11.3,.8,f'未完成维修工单：{len(work)} 张',2100),
    deck.shape(.8,4.3,11.3,1.3,fill=o.WARN_SOFT),text(1,4.55,10.9,.9,'库存差额不等于实际缺货；告警不等于停机。建议先核查业务分配与检修记录。')])
page('按业务问题体验平台',sum([o.bullet(deck,.8,1.6+i*1.3,11.5,1,head,body,str(i+1)) for i,(head,body) in enumerate([
    ('问数与分析','今年前11个月，销售额和毛利率怎么样？'),('报告与PPT','华东利润跟上了吗？把报告做成汇报PPT。'),('持续跟踪与应用','保存仪表盘，查看暂停的定时任务，再构建制造运营工作台。')])],[]))
page('使用边界',sum([o.bullet(deck,.8,1.6+i*1.2,11.5,1,head,body) for i,(head,body) in enumerate([
    ('固定历史样例','虚构数据；快照2026-12-06；12月不参与完整月比较。'),('同口径比较','客户地区与工厂地区分开；汇总毛利率不平均行比率。'),('明确人工确认','维修动作需要确认；任务默认暂停；应用需要在构建器预览后发布。'),('区分参考与现场','本文件是离线参考。平台现场生成结果另存真实会话和数据集。')])],[]))
o.pack(deck,args.output/'report.pptx','制造经营参考演示')
o.validate(args.output/'report.pptx')
print('Reference report and editable PPTX generated')
