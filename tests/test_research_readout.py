import unittest
from scanner.research_readout import build_readout, links

class ResearchReadoutTests(unittest.TestCase):
 def test_later_daily_close_is_not_presented_as_below_old_resistance(self):
  c={'analysis_draft':{'status':'AVAILABLE','reference_close':100,'trend':'MIXED','supports':[{'price':95}],'resistances':[{'price':101}]},'quality':{'missing_expected_starts':['2026-11-05T17:30:00Z'],'missing_expected_bar_count':1},'review':{'status':'WAIT'}}
  r=build_readout({'close':104,'change':2,'daily_relative_volume_proxy':.8},c,{}, {})
  self.assertIn('高於舊壓力',r['data']['interpretation']);self.assertIn('截止時間不同',r['data']['interpretation'])
  self.assertFalse(r['order_authorized']);self.assertIn('11-05',r['limitations'][0])
 def test_unverified_real_social_content_remains_visible_without_aggregate(self):
  s={'evidence':[{'summary':'作者討論記憶體訂單。','url':'https://example.org/post'}],'sample_count':1,'verified_sample_count':0,'sentiment':'UNKNOWN'}
  r=build_readout({}, {}, {},s)
  self.assertIn('記憶體訂單',r['social']['summary']);self.assertIn('時間未核實',r['social']['interpretation'])
  self.assertEqual(r['social']['verified_samples'],0)
 def test_sources_cannot_introduce_script_urls_or_credentials(self):
  self.assertEqual(links([{'url':'javascript:alert(1)'},{'url':'https://secret@example.com'}]),[])
 def test_chart_narrative_does_not_replace_raw_integrity_limits(self):
  c={'research_analysis':{'summary':'收市100','interpretation':'60小時反彈。','limitations':['仍缺一根歷史線。']},'analysis_draft':{'status':'AVAILABLE'},'review':{'status':'WAIT'}}
  r=build_readout({},c,{},{});self.assertEqual(r['data']['facts'],'收市100');self.assertIn('仍缺一根',r['limitations'][0]);self.assertFalse(r['order_authorized'])
