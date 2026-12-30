"""Loopback-only tests with temporary settings. No TV or home network required."""
import contextlib
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import tv
from websockets.sync.server import serve
from websockets.exceptions import ConnectionClosed


def wait_until(fn, timeout=5):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if fn():
            return
        time.sleep(.03)
    raise AssertionError("State transition timed out")


class SimulatedTV:
    def __init__(self):
        self.key=secrets.token_hex(16)
        self.requests=[]
        self.registrations=[]
        self.buttons=[]
        self.mute=False
        self.level=18
        self.current="com.webos.app.hdmi1"
        self.channels=[]
        self.deny=False

    def __call__(self,ws):
        try:
            if ws.request.path=="/pointer":
                for frame in ws:
                    self.buttons.append(frame)
                return
            self.channels.append(ws)
            for raw in ws:
                msg=json.loads(raw)
                params=msg["payload"]
                def reply(kind,data):
                    ws.send(json.dumps({"id":msg["id"],"type":kind,"payload":data}))
                if msg["type"]=="register":
                    self.registrations.append(params.get("client-key"))
                    if self.deny:
                        reply("error",{})
                        return
                    if not params.get("client-key"):
                        reply("response",{"pairingType":"PROMPT"})
                        time.sleep(.12)
                    reply("registered",{"client-key":self.key})
                    continue
                uri=msg["uri"]
                self.requests.append((uri,params))
                data={"returnValue":True}
                if uri=="ssap://"+tv.POINTER:
                    data["socketPath"]="ws://127.0.0.1:3000/pointer"
                elif uri.endswith("getExternalInputList"):
                    data["devices"]=[{"id":"HDMI_1","label":"HDMI 1"}]
                elif uri.endswith("listLaunchPoints"):
                    data["launchPoints"]=[{"id":"youtube.leanback.v4","title":"YouTube"}]
                elif uri.endswith("volumeUp"):
                    self.level+=1
                elif uri.endswith("volumeDown"):
                    self.level-=1
                elif uri.endswith("setMute"):
                    self.mute=params["mute"]
                elif uri.endswith("getVolume"):
                    data["volumeStatus"]={"volume":self.level,"muteStatus":self.mute}
                elif uri.endswith("getForegroundAppInfo"):
                    data["appId"]=self.current
                elif uri.endswith("/launch"):
                    self.current=params["id"]
                elif uri.endswith("/switchInput"):
                    self.current="com.webos.app.hdmi1"
                elif uri.endswith("/rewind"):
                    reply("error",{"returnValue":False})
                    continue
                reply("response",data)
        except ConnectionClosed:
            pass


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.sim=SimulatedTV()

    def launch(self,secure=False):
        ctx=None
        if secure:
            if not shutil.which("openssl"):
                self.skipTest("OpenSSL unavailable for the temporary local TV certificate")
            key,cert=self.root/"test.key",self.root/"test.pem"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes",
                            "-subj","/CN=localhost","-days","1","-keyout",str(key),
                            "-out",str(cert)],check=True,capture_output=True)
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert,key)
        self.mode="secure" if secure else "legacy"
        fake=serve(self.sim,"127.0.0.1",0,ssl=ctx)
        threading.Thread(target=fake.serve_forever,daemon=True).start()
        self.stack.callback(fake.shutdown)
        self.stack.enter_context(patch.dict(tv.PORTS,{self.mode:fake.socket.getsockname()[1]}))
        self.stack.enter_context(patch.object(tv,"lan",side_effect=lambda ip:ip=="127.0.0.1"))
        self.remote = tv.Remote(self.root)
        self.stack.callback(self.remote.close)

    def api(self, path, expect=200, **kw):
        """Exercise the same Remote methods as the Windows UI."""
        def dispatch():
            if path == "connect":
                self.remote.begin(kw)
            elif path == "control":
                self.remote.action(kw)
            else:
                self.assertEqual(path, "status")
        if expect == 400:
            with self.assertRaises(tv.Problem):
                dispatch()
        else:
            dispatch()
        return self.remote.status()

    def pair(self):
        self.api("connect",ip="127.0.0.1",mode=self.mode)
        wait_until(lambda:self.api('status')['phase']=="pairing")
        wait_until(lambda:self.api('status')['volume']==18)
        s=self.api('status')
        self.assertEqual(s['current'],'HDMI 1')
        self.assertNotIn(self.sim.key,json.dumps(s))
        if os.name != "nt":
            self.assertEqual((self.root/'tv.json').stat().st_mode & 0o777,0o600)

    def test_paired_secure_remote(self):
        self.launch(True)
        self.pair()
        self.assertTrue(tv.load_file(self.root/'tv.json',{})['pin'])
        for k,v in [('HOME',None),('ENTER',None),('BACK',None),('move',[5,7]),('click',None),
                    ('volUp',None),('volDown',None),('mute',None),('channelUp',None),
                    ('channelDown',None),('app','youtube.leanback.v4'),('input','HDMI_1'),
                    ('play',None),('pause',None),('fastForward',None),
                    ('text','Café 123'),('backspace',None),('submit',None)]:
            self.api('control',action=k,value=v)
        wait_until(lambda:len(self.sim.buttons)==5)
        self.assertEqual(self.sim.buttons[0],"type:button\nname:HOME\n\n")
        self.assertEqual(self.sim.buttons[3],"type:move\ndx:5\ndy:7\ndown:0\n\n")
        self.assertEqual(self.sim.level,18)
        self.assertTrue(self.sim.mute)
        self.assertIn(('ssap://tv/switchInput',{'inputId':'HDMI_1'}),self.sim.requests)
        self.assertIn(('ssap://com.webos.service.ime/insertText',{'text':'Café 123','replace':False}),self.sim.requests)
        self.api('control',action='rewind',expect=400)
        self.assertEqual(self.api('status')['phase'],'ready')
        self.api('control',action='off',expect=400)
        self.assertEqual(self.api('control',action='off',confirm=True)['phase'],'standby')

    def test_reconnect_preserves_pairing(self):
        self.launch(True)
        self.pair()
        self.api('control',action='volUp')
        self.sim.channels[0].close()
        wait_until(lambda:len(self.sim.registrations)>1,timeout=9)
        wait_until(lambda:self.api('status')['phase']=='ready')
        self.assertEqual(self.sim.registrations,[None,self.sim.key])
        self.assertEqual(self.sim.level,19)

    def test_legacy_and_restart(self):
        self.launch()
        self.pair()
        self.remote.close()
        reopened=tv.Remote(self.root)
        try:
            wait_until(lambda:reopened.status()['phase']=='ready')
            self.assertEqual(self.sim.registrations[-1],self.sim.key)
        finally:
            reopened.close()

    def test_declined_prompt(self):
        self.launch()
        self.sim.deny=True
        self.api('connect',ip='127.0.0.1',mode=self.mode)
        wait_until(lambda:self.api('status')['phase']=='error')
        self.assertFalse((self.root/'tv.json').exists())

    def test_first_run_has_no_personal_settings(self):
        client = tv.Remote(self.root)
        self.addCleanup(client.close)
        state = client.status()
        self.assertEqual(state["phase"], "setup")
        self.assertEqual(state["ip"], "")
        self.assertEqual(state["mac"], "")
        self.assertFalse(state["paired"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_volume_and_standby(self):
        self.assertEqual(tv.volume_fields({"volume":0,"muted":False}),{"volume":0,"muted":False})
        self.assertEqual(len(tv.wake_packet("02:00:00:00:00:01")),102)
        self.assertTrue(tv.lan("10.0.0.1"))
        self.assertFalse(tv.lan("127.0.0.1"))

    def test_private_settings_are_not_in_the_status_view(self):
        client = tv.Remote(self.root)
        self.addCleanup(client.close)
        client.saved = {"key": secrets.token_hex(16), "pin": secrets.token_hex(32)}
        state = json.dumps(client.status())
        for secret in client.saved.values():
            self.assertNotIn(secret, state)


if __name__ == "__main__":
    unittest.main()
