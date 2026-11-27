import json, tempfile, threading, unittest, urllib.request, urllib.error, http.client
from pathlib import Path
from unittest.mock import patch
from jam import web
from jam.core import Store, SegmentWriter, DEFAULT

class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name); self.state=self.root/'state'; self.state.mkdir(); self.run=self.root/'run'; self.run.mkdir(); self.store=Store(self.root/'recordings'); self.saved=[]
        self.patches=[patch.object(web,'STATE',self.state),patch.object(web,'AUTH',self.state/'auth.json'),patch.object(web,'RUN',self.run),patch.object(web,'STORE',self.store),patch.object(web.subprocess,'run')]
        for p in self.patches:p.start()
        web.SESSIONS.clear(); web.FAILS.clear(); self.server=web.Server(('127.0.0.1',0),web.Handler); self.port=self.server.server_port; self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start(); self.cookie=''
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); [p.stop() for p in reversed(self.patches)]; self.tmp.cleanup()
    def request(self,path,body=None,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5); h={'Cookie':self.cookie}; h.update(headers or {}); method='GET'
        if body is not None:
            method='POST'; h={'Content-Type':'application/json','Origin':f'http://127.0.0.1:{self.port}','X-Jam-Request':'1',**h}; body=json.dumps(body).encode()
        conn.request(method,path,body=body,headers=h); r=conn.getresponse(); out=r.read(); status=r.status; headers=dict(r.getheaders()); conn.close()
        if 'Set-Cookie' in headers:self.cookie=headers['Set-Cookie'].split(';')[0]
        return status,headers,out
    def login(self):
        self.assertEqual(self.request('/api/setup',{'password':'test-long-password'})[0],200)
    def test_auth_csrf_login_settings_and_range(self):
        self.assertEqual(self.request('/')[0],200); self.assertEqual(self.request('/api/settings')[0],401)
        self.assertEqual(self.request('/api/setup',{'password':'test-long-password'}, {'Origin':'http://evil.example'})[0],403)
        self.assertEqual(self.request('/api/setup',{'password':'short'})[0],400); self.login()
        self.assertEqual(self.request('/api/setup',{'password':'test-long-password'})[0],409)
        status,_,data=self.request('/api/settings'); self.assertEqual(status,200); self.assertEqual(json.loads(data)['seconds'],900)
        self.assertEqual(self.request('/api/settings',DEFAULT|{'mode':'midi'})[0],200); self.assertEqual(json.loads((self.state/'settings.json').read_text())['mode'],'midi')
        self.assertEqual(self.request('/api/record',{'record':True})[0],200); self.assertTrue(json.loads((self.run/'command.json').read_text())['record'])
        w=SegmentWriter(self.store,100,2,DEFAULT|{'seconds':1}); w.write(bytes(range(60))*10); w.close(); m=self.store.sessions()[0]; file=m['files'][0]['name']; url='/audio/'+m['id']+'/'+file
        status,h,data=self.request(url,headers={'Range':'bytes=0-43'}); self.assertEqual(status,206); self.assertEqual(len(data),44); self.assertEqual(data[:4],b'RIFF')
        self.assertEqual(self.request('/audio/../state/auth.json')[0],404)
        self.assertEqual(self.request('/api/rename',{'id':m['id'],'title':'Good jam'})[0],200); self.assertEqual(self.store.sessions()[0]['title'],'Good jam'); self.assertEqual(self.request('/api/favorite',{'id':m['id'],'favorite':True})[0],200); self.assertEqual(self.request('/api/delete',{'id':m['id']})[0],400)
        self.assertEqual(self.request('/api/logout',{})[0],200); self.assertEqual(self.request(url)[0],401)
        self.assertEqual(self.request('/api/login',{'password':'test-long-password'})[0],200)
    def test_invalid_host_rejected(self):
        self.assertEqual(self.request('/',headers={'Host':'evil.example'})[0],403)
