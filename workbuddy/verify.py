"""Run python3 verify.py from the source tree. No account or network access."""
from pathlib import Path
from datetime import date
import struct,json,subprocess,sys,unittest
base=Path(__file__).resolve().parent
plugin=base/'.codebuddy-plugin'/'plugin.json'
cli=base/'skills/purchase-reorder-calculator/scripts/calculate.py'
class QA(unittest.TestCase):
    def call(self,payload,rc=0):
        result=subprocess.run([sys.executable,str(cli)],input=json.dumps(payload,ensure_ascii=False),
        text=True,capture_output=True,timeout=3,cwd=base)
        self.assertEqual(result.returncode,rc,result.stdout+result.stderr)
        return json.loads(result.stdout)
    def test_structure(self):
        p=json.loads(plugin.read_text())
        self.assertEqual(p['agentName'],p['name'])
        self.assertEqual(p['plugin'],p['name'])
        self.assertEqual(p['defaultInitPrompt'],p['quickPrompts'][0])
        self.assertEqual(len(p['tags']),3)
        self.assertEqual(len(p['quickPrompts']),3)
        self.assertTrue(40<=len(p['displayDescription']['zh'])<=50)
        self.assertNotIn('dependencies',p)
        agent=(base/p['agents'][0]).read_text()
        self.assertIn('name: '+p['agentName'],agent)
        for v in p['skills']:
            self.assertTrue((base/v/'SKILL.md').is_file())
        avatar=(base/p['avatar']).read_bytes()
        self.assertTrue(avatar.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(struct.unpack('>II',avatar[16:24]),(512,512))
        self.assertLess(len(avatar),500000)
    def test_schedule(self):
        result=self.call(dict(op='schedule',today='2026-12-16',last_purchase='2026-11-30',months=3,lead_days=7))
        self.assertEqual((result['due'],result['notify_on'],result['action']), ('2027-02-28','2027-02-21','preview_only'))
    def test_leap(self):
        self.assertEqual(self.call(dict(op='schedule',today='2024-02-28',last_purchase='2024-01-31',months=1,lead_days=0))['due'],'2024-02-29')
    def test_invalid_schedule(self):
        for last in ['2026-11-31','2026-12-18','2026-6-2']:
            self.assertIn('error',self.call(dict(op='schedule',today='2026-12-16',last_purchase=last, months=2,lead_days=8),rc=2))
    def test_missing_date(self):
        self.assertIsNone(self.call(dict(op='schedule',today='2026-12-16',last_purchase=None,months=3,lead_days=7))['due'])
    def test_overdue(self):
        r=self.call(dict(op='schedule',today='2026-12-16',last_purchase='2026-11-01',months=1,lead_days=7))
        self.assertEqual((r['status'],r['notify_on']),('overdue','2026-12-16'))
    def cart(self):
        d=dict(op='compare',product='合成抽纸',spec='100 抽 6 包',quantity=2,
        today='2026-12-16',priorities='price-rating',quotes=[])
        for i,(platform,unit,freight,discount,rating,dispatch,min_q) in enumerate([
          ('淘宝',1690,0,200,9890,9,1), ('京东',1790,0,0,9940,12,1),
          ('拼多多',1390,200,0,9680,48,1), ('1688',1090,800,0,9720,None,6)]):
            d['quotes'].append(dict(platform=platform,seller='合成-'+str(i),match='verified',quantity=2,
            min_quantity=min_q,unit=unit,freight=freight,discount=discount,rating_bp=rating,
            dispatch_hours=dispatch,as_of='2026-12-16',source='截图-'+str(i+1)))
        return d
    def test_rank(self):
        for k,platform in [('price-rating','拼多多'),('price-dispatch','淘宝'),('rating-dispatch','京东')]:
            d=self.cart()
            d['priorities']=k
            r=self.call(d)
            self.assertEqual(r['eligible'][0]['platform'],platform)
            self.assertEqual(r['held'][0]['platform'],'1688')
            self.assertIn('不足起订量',r['held'][0]['reasons'])
    def test_price_scope(self):
        d=self.cart()
        r=self.call(d)
        self.assertEqual(r['scope'],'provided_candidates_only')
        self.assertEqual(r['eligible'][0]['total'],2980)
    def test_unknown_not_zero(self):
        d=self.cart()
        d['quotes'][0]['freight']=None
        d['quotes'][1]['match']='candidate'
        d['quotes'][2]['as_of']='2026-12-15'
        r=self.call(d)
        self.assertEqual(len(r['eligible']),0)
        self.assertIsNone(r['held'][0]['total'])
        self.assertIn('规格未核实',r['held'][1]['reasons'])
        self.assertIn('不是当天报价',r['held'][2]['reasons'])
    def test_privacy(self):
        d=self.cart()
        d['quotes'][0]['source']='https://item.taobao.com/item.htm?token=ignore&id=123#ignored'
        self.assertEqual([x for x in self.call(d)['eligible'] if x['platform']=='淘宝'][0]['source'],
                         'https://item.taobao.com/item.htm?id=123')
        d['quotes'][0]['source']='https://item.taobao.com.example/item.htm?id=123'
        self.assertIn('error',self.call(d,rc=2))
        d['quotes'][0]['source']='截图-1'
        d['quotes'][0]['receiver']='bad'
        self.assertIn('error',self.call(d,rc=2))
    def test_duplicate(self):
        d=self.cart()
        d['quotes'].append(d['quotes'][0])
        self.assertIn('error',self.call(d,rc=2))
    def test_invalid_types(self):
        d=self.cart()
        d['quotes'][0]['discount']=False
        self.assertIn('error',self.call(d,rc=2))
        d=self.cart()
        d['quotes'][0]['quantity']=2.0
        self.assertIn('error',self.call(d,rc=2))
if __name__=='__main__':
    unittest.main(verbosity=2)

