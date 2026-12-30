import unittest
from unittest.mock import Mock, patch
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from howietv import App, DemoRemote, DEMO_IP
from tv import Problem, lan

class DesktopTests(unittest.TestCase):
    def test_demo_controls(self):
        self.assertFalse(lan(DEMO_IP))
        r=DemoRemote()
        self.assertEqual(r.status()["ip"],DEMO_IP)
        r.action({"action":"volUp"})
        self.assertEqual(r.status()["volume"],25)
        r.action({"action":"mute"})
        self.assertTrue(r.status()["muted"])
        r.action({"action":"input","value":"HDMI_2"})
        self.assertEqual(r.status()["current"],"HDMI 2")
        r.action({"action":"app","value":"netflix"})
        self.assertEqual(r.status()["current"],"Netflix")
        r.action({"action":"off","confirm":True})
        self.assertEqual(r.status()["phase"],"standby")
        r.wake()
        self.assertEqual(r.status()["phase"],"ready")

    def test_dispatch_never_replays_to_new_session(self):
        a=App.__new__(App)
        a.demo=False
        a.remote=Mock()
        a.remote.status.return_value={"phase":"ready"}
        a.remote.session=object()
        a.enqueue=Mock(return_value=True)
        self.assertTrue(a.send("volUp"))
        fn=a.enqueue.call_args.args[0]
        a.remote.session=object()
        with self.assertRaises(Problem):
            fn()
        a.remote.action.assert_not_called()
    def test_dispatch_honors_confirmation(self):
        a=App.__new__(App)
        a.demo=True
        a.remote=Mock()
        a.remote.status.return_value={"phase":"ready"}
        a.enqueue=Mock(return_value=True)
        self.assertTrue(a.send("off",confirm=True))
        a.enqueue.call_args.args[0]()
        a.remote.action.assert_called_once_with({"action":"off","value":None,"confirm":True})

if __name__=="__main__":
    unittest.main()
