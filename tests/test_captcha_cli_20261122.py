import sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'scripts')]
import mvp_ad_flow as flow
from qqreader.maa.client import Screenshot
CAP=[['安全验证',[1,1,30,20]],['拖动下方滑块完成拼图',[1,30,100,30]]]
CLEAR=[['今日已获赠币90',[1,1,100,30]],['礼物(0/12)',[1,30,100,30]]]
def client(rows):
 it=iter(rows);current=[]
 def screen():
  try:current[:]=next(it)
  except StopIteration:pass          # 新流程会多观测一次（求解后复核 + step7 终检）
  return Screenshot(b'offline',720,1280)
 return SimpleNamespace(screencap=screen,recognize=lambda *a:SimpleNamespace(text_boxes=lambda:list(current)))
class DedicatedCli(unittest.TestCase):
 def test_cli_success_needs_fresh_non_captcha_ocr(self):
  # 2026-11-24d：求解器改成 Popen 流式 + 硬截止（见 run_captcha_solver），
  # 这里只验证「rc=0 且复核画面无验证码才算通过」。
  c=client([CAP,CLEAR])
  with tempfile.TemporaryDirectory() as t,patch.object(flow,'LOG_DIR',Path(t)),patch.object(flow,'_run_solver_once',return_value=(0,False,['[result] SOLVED'])) as once,patch.object(flow.time,'sleep'):
   self.assertEqual(flow.step7_captcha(c,'test.json'),CLEAR)
   self.assertEqual(once.call_args.args[0],'test.json')
   self.assertEqual(once.call_args.args[1],flow.CAPTCHA_SLIDE_ROUNDS)
 def test_solver_command_is_the_project_cli(self):
  import inspect
  src=inspect.getsource(flow._run_solver_once)
  self.assertIn("live_captcha_auto.py",src)
  self.assertIn('--max-rounds',src)
  self.assertIn('taskkill',inspect.getsource(flow._kill_tree))
 def test_zero_exit_with_captcha_still_present_is_blocked(self):self.check_block(0,CAP)
 def test_nonzero_exit_is_blocked_even_with_clear_ocr(self):self.check_block(2,CLEAR)
 def test_empty_post_ocr_is_blocked(self):self.check_block(0,[])
 def check_block(self,code,post):
  c=client([CAP,post])
  with tempfile.TemporaryDirectory() as t,patch.object(flow,'LOG_DIR',Path(t)),patch.object(flow,'_run_solver_once',return_value=(code,False,[])),patch.object(flow.time,'sleep'):
   with self.assertRaises(flow.AdCaptchaBlocked):flow.step7_captcha(c,'test.json')
 def test_cli_exception_returns_21(self):
  c=client([CAP]);
  with tempfile.TemporaryDirectory() as t,patch.object(flow,'LOG_DIR',Path(t)),patch.object(flow,'_run_solver_once',side_effect=OSError('offline child error')),patch.object(flow,'_main',side_effect=lambda:flow.step7_captcha(c,'test.json')):
   self.assertEqual(flow.main(),21)
 def test_plain_ocr_does_not_launch_any_solver(self):
  c=client([CAP])
  with patch.object(flow.subprocess,'run') as run:
   self.assertEqual(flow.ocr_rows(c),CAP);run.assert_not_called()
class ChildOutputEncoding(unittest.TestCase):
 def test_full_counter_survives_legacy_parent_codepage(self):
  import os,subprocess,mvp_daily as daily
  real_run=subprocess.run
  code="print('礼物：(11, 12) → (12, 12)\n赠币：158 → 164\n礼物增加=True 赠币增加=True')"
  calls=[]
  def offline_child(command,**kwargs):
   calls.append(command)
   if len(calls)>1:raise AssertionError('fresh full quota must not be retried')
   return real_run([sys.executable,'-c',code],**kwargs)
  with tempfile.TemporaryDirectory() as t,patch.object(daily,'LOG_DIR',Path(t)),patch.object(daily.subprocess,'run',side_effect=offline_child),patch('subprocess._text_encoding',return_value='gbk'),patch.dict(os.environ,{'PYTHONIOENCODING':'utf-8'}):
   result=daily.step_ads(sys.executable,12,full=True)
  self.assertTrue(result['ok']);self.assertEqual(result['evidence']['final'],12);self.assertEqual(len(calls),1)

if __name__=='__main__':unittest.main()
