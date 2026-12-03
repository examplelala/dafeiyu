"""Shared phone location, stale-source safety, HTTP permissions and task consumption."""
import datetime as dt
import http.client
import io
import urllib.parse
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import Store
from core.location import LocationRepository, read_location, update_link
from reminder_core.repository import TaskRepository
from reminder_core.task_service import TaskService
from reminder_core.worker import Worker
from mcd_check import DEFAULT_CONFIG, state_key, notification
from location_mcp import respond

STAMP=dt.datetime(2026,11,24,12,tzinfo=dt.timezone(dt.timedelta(hours=8)))
PHONE='a'*32
OTHER='b'*32


def fix(**changes):
    # Explicit test fixture, not the user's current position.
    return {'device_id':PHONE,'latitude':30.5,'longitude':104.1,'accuracy_m':30,
            'observed_at':STAMP.isoformat(),'coordinate_system':'GCJ-02','source':'amap-phone',**changes}


class LocationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'location.sqlite3')
        self.time=STAMP
        self.locations=LocationRepository(self.store,lambda:self.time)

    def test_one_phone_source_switch_and_disable_clear_previous_coordinates(self):
        self.assertFalse(self.locations.status()['usable'])
        self.locations.enable(PHONE)
        self.assertTrue(self.locations.report(fix())['usable'])
        with self.assertRaises(ValueError):self.locations.report(fix(device_id=OTHER))
        self.assertEqual(self.locations.enable(OTHER)['fix'],{})
        self.assertFalse(self.locations.status()['usable'])
        self.locations.report(fix(device_id=OTHER))
        self.assertEqual(self.locations.disable()['fix'],{})
        self.assertFalse(self.locations.status()['enabled'])

    def test_computer_and_phone_locations_have_separate_owners_and_records(self):
        self.locations.enable(PHONE);self.locations.report(fix())
        computer=LocationRepository(self.store,lambda:self.time,kind='computer')
        computer.enable(OTHER)
        with self.assertRaises(ValueError):computer.report(fix(device_id=OTHER))
        computer.report(fix(device_id=OTHER,source='amap-computer',latitude=29.5))
        self.assertEqual(computer.status()['fix']['latitude'],29.5)
        self.assertEqual(self.locations.status()['fix']['latitude'],30.5)
        self.assertEqual(read_location(self.store.path,self.time,kind='computer')['fix']['source'],'amap-computer')
        computer.disable()
        self.assertTrue(self.locations.status()['usable'])
        self.assertFalse(computer.status()['usable'])

    def test_preferred_location_uses_phone_then_computer_then_none(self):
        from core.location import preferred_location
        path=self.store.path
        self.assertIsNone(preferred_location(path,self.time))
        self.locations.enable(PHONE);self.locations.report(fix())
        self.time+=dt.timedelta(hours=1)
        computer=LocationRepository(self.store,lambda:self.time,kind='computer')
        computer.enable(OTHER);computer.report(fix(device_id=OTHER,source='amap-computer',latitude=29.5,
                                                    observed_at=self.time.isoformat()))
        self.assertEqual(preferred_location(path,self.time)['kind'],'phone')
        later=STAMP+dt.timedelta(hours=6,seconds=1)
        self.assertEqual(preferred_location(path,later)['kind'],'computer')
        self.assertEqual(preferred_location(path,later)['fix']['latitude'],29.5)
        self.assertIsNone(preferred_location(path,STAMP+dt.timedelta(hours=7,seconds=2)))

    def test_time_precision_and_coordinate_validation(self):
        self.locations.enable(PHONE)
        for change in [{'accuracy_m':1001},{'accuracy_m':None},{'accuracy_m':0},{'accuracy_m':float('nan')},
                       {'latitude':True},{'longitude':float('inf')},{'coordinate_system':'WGS-84'},
                       {'observed_at':0},{'observed_at':'2026-11-24T12:00:00'},
                       {'observed_at':(STAMP-dt.timedelta(minutes=11)).isoformat()},
                       {'observed_at':(STAMP+dt.timedelta(minutes=3)).isoformat()}]:
            with self.subTest(change=change),self.assertRaises(ValueError):self.locations.report(fix(**change))
        self.locations.report(fix())
        self.time+=dt.timedelta(hours=6,seconds=1)
        self.assertFalse(self.locations.status()['usable'])
        self.assertFalse(read_location(self.store.path,self.time)['usable'])

    def test_conversion_uses_server_web_key_validates_result_and_hides_transport_secrets(self):
        from app.location_conversion import convert
        root=Path(self.temp.name)
        (root/'map-config.json').write_text(json.dumps({'js_key':'wrong-platform-fixture','web_key':'private-web-fixture'}))
        class Opener:
            def open(self,url,timeout):
                self.url=url
                return io.BytesIO(b'{"status":"1","locations":"104.102,30.498"}')
        opener=Opener();body={'longitude':104.1,'latitude':30.5}
        self.assertEqual(convert(root,body,opener),{'longitude':104.102,'latitude':30.498,'coordinate_system':'GCJ-02'})
        query=urllib.parse.parse_qs(urllib.parse.urlsplit(opener.url).query)
        self.assertEqual(query['key'],['private-web-fixture']);self.assertEqual(query['coordsys'],['gps'])
        for invalid in [{'longitude':True,'latitude':30},body|{'latitude':float('nan')},body|{'longitude':181},body|{'key':'caller-key'}]:
            with self.assertRaises(ValueError):convert(root,invalid,opener)
        with patch.object(opener,'open',side_effect=RuntimeError('https://example.test/?key=private-web-fixture')):
            with self.assertRaises(ValueError) as ctx:convert(root,body,opener)
            self.assertNotIn('private-web-fixture',str(ctx.exception))
        for response in [b'{"status":"1","locations":"nan,30"}',b'{"status":"1","locations":"104,30;105,31"}',b'{"status":"0","infocode":"10009","info":"private-web-fixture"}',b'[]']:
            with patch.object(opener,'open',return_value=io.BytesIO(response)):
                with self.assertRaises(ValueError) as ctx:convert(root,body,opener)
                self.assertNotIn('private-web-fixture',str(ctx.exception))
        self.assertEqual(self.locations.status()['fix'],{})

    def test_place_lookup_uses_existing_gcj_coordinate_and_failure_does_not_affect_fix(self):
        from app.location_conversion import place
        root=Path(self.temp.name)
        (root/'map-config.json').write_text(json.dumps({'web_key':'place-fixture-secret'}))
        class Opener:
            def open(self,url,timeout):
                self.url=url
                return io.BytesIO(json.dumps({'status':'1','regeocode':{'formatted_address':'测试市示例区示例路'}}).encode())
        opener=Opener();body={'longitude':104.1,'latitude':30.5}
        self.assertEqual(place(root,body,opener)['label'],'测试市示例区示例路')
        query=urllib.parse.parse_qs(urllib.parse.urlsplit(opener.url).query)
        self.assertEqual(query['location'],['104.100000,30.500000']);self.assertEqual(query['extensions'],['base'])
        with patch.object(opener,'open',return_value=io.BytesIO(json.dumps({'status':'1','regeocode':{'formatted_address':[],'addressComponent':{'province':'重庆市','city':[],'district':'示例区','township':'示例街道'}}}).encode())):
            self.assertEqual(place(root,body,opener)['label'],'重庆市示例区示例街道')
        self.locations.enable(PHONE);self.locations.report(fix())
        with patch.object(opener,'open',side_effect=RuntimeError('https://example.test/?key=place-fixture-secret')):
            with self.assertRaises(ValueError) as ctx:place(root,body,opener)
            self.assertNotIn('place-fixture-secret',str(ctx.exception))
        self.assertTrue(self.locations.status()['usable']);self.assertEqual(self.locations.status()['fix']['latitude'],30.5)

    def test_delayed_report_cannot_overwrite_newer_fix(self):
        self.locations.enable(PHONE)
        self.locations.report(fix())
        with self.assertRaises(ValueError):
            self.locations.report(fix(observed_at=(STAMP-dt.timedelta(minutes=1)).isoformat()))

    def test_scheduled_mobile_task_skips_missing_and_stale_location_without_mcp(self):
        repo=TaskRepository(self.store);service=TaskService(repo,lambda:self.time)
        for condition in ['missing','stale']:
            if condition=='stale':
                self.locations.enable(PHONE);self.locations.report(fix());self.time+=dt.timedelta(hours=7)
            task=service.create({'title':'手机附近优惠','action':'mcd','mcd':{'location_mode':'mobile'}},internal=True)
            with patch('mcd_check.collect',side_effect=AssertionError('must not query an old position')):
                Worker(repo,service).run_ready(limit=1,task_id=task['id'])
            result=repo.get(task['id'])
            self.assertEqual(result['status'],'completed')
            self.assertEqual(result['result']['status'],'skipped')
            self.assertEqual(repo.rows('work_notifications'),[])
        with self.store.connect() as db:
            self.assertEqual(db.execute('select count(*) from mcd_deal_state').fetchone()[0],0)

    def test_task_resolves_valid_latest_location_each_run(self):
        repo=TaskRepository(self.store);service=TaskService(repo,lambda:self.time)
        self.locations.enable(PHONE);self.locations.report(fix())
        task=service.create({'title':'手机附近','action':'mcd','mcd':{'location_mode':'mobile'}},internal=True)
        params,result=service.prepare(task)
        self.assertIsNone(result)
        self.assertEqual(params['mcd']['latitude'],30.5)
        self.assertEqual(params['_location']['accuracy_m'],30)
        self.time+=dt.timedelta(minutes=1)
        self.locations.report(fix(latitude=29.5,observed_at=self.time.isoformat()))
        params,_=service.prepare(task)
        self.assertEqual(params['mcd']['latitude'],29.5)

    def test_mobile_gps_jitter_does_not_reset_deduplication_key(self):
        a=DEFAULT_CONFIG|{'location_mode':'mobile'};b=a|{'latitude':a['latitude']+.0001}
        self.assertEqual(state_key(a),state_key(b))
        self.assertNotEqual(state_key(DEFAULT_CONFIG),state_key(DEFAULT_CONFIG|{'latitude':30}))
        result={'deals':[],'successful_stores':[],'stores':[],'config':a}
        _,active=notification(result,{'old-city-store':{'beef':20}})
        self.assertEqual(active,{})

    def test_shared_mcp_hides_stale_coordinates_and_has_no_mcd_dependency(self):
        answer=respond({'id':1,'method':'tools/list'},self.store.path)
        self.assertEqual([t['name'] for t in answer['result']['tools']],['get-current-location'])
        self.locations.enable(PHONE);self.locations.report(fix())
        request={'id':2,'method':'tools/call','params':{'name':'get-current-location','arguments':{}}}
        with patch('location_mcp.read_location',side_effect=lambda _,**kw:read_location(self.store.path,self.time,**kw)):
            value=json.loads(respond(request,self.store.path)['result']['content'][0]['text'])
            self.assertTrue(value['usable'])
            self.assertEqual(value['fix']['longitude'],104.1)
            self.time+=dt.timedelta(hours=7)
            value=json.loads(respond(request,self.store.path)['result']['content'][0]['text'])
            self.assertFalse(value['usable']);self.assertEqual(value['fix'],{})
            self.assertIn('device=phone', value['update']['url'])
            self.assertIn('device=computer', value['computer']['update']['url'])
            self.assertNotIn('latitude', value['update']['url'])

    def test_refresh_link_uses_public_host_and_never_a_caller_supplied_redirect(self):
        root = Path(self.temp.name)
        config = root / 'public-access' / 'config.json'
        config.parent.mkdir()
        config.write_text(json.dumps({'hosts': ['location.example.test'], 'secret': 'private-fixture'}))
        link = update_link(root)
        self.assertEqual(link['url'], 'https://location.example.test/location-update?device=phone')
        self.assertNotIn('private-fixture', str(link))
        config.write_text(json.dumps({'hosts': ['evil.test/?redirect=other']}))
        self.assertTrue(update_link(root)['url'].startswith('http://127.0.0.1:8765/'))
        with self.assertRaises(ValueError): update_link(root, 'invalid')



class LocationHTTPTests(unittest.TestCase):
    def setUp(self):
        from serve import Console
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.server=Console(('127.0.0.1',0),Path(self.temp.name)/'data.sqlite3','test-location-password')
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown();self.server.server_close();self.thread.join(5)

    def request(self,path,body=None,auth=True,token=True):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        headers={}
        if auth:headers['Cookie']='reminder_session='+self.server.session
        if token:headers['X-Reminder-Token']=self.server.token
        conn.request('GET' if body is None else 'POST',path,body=None if body is None else json.dumps(body),headers=headers)
        response=conn.getresponse();raw=response.read();status=response.status;headers=dict(response.getheaders());conn.close()
        return status,raw,headers

    def test_api_requires_login_and_mutations_require_page_token(self):
        self.assertEqual(self.request('/api/location',auth=False)[0],401)
        self.assertNotIn('area',json.loads(self.request('/api/location')[1]))
        self.assertEqual(self.request('/api/location/area')[0],404)
        self.assertEqual(self.request('/api/location/enable',{'device_id':PHONE},token=False)[0],403)
        self.assertEqual(self.request('/api/location/enable',{'device_id':PHONE})[0],200)
        self.assertEqual(self.request('/api/location/report',{'device_id':PHONE})[0],400)
        self.assertEqual(self.request('/api/location/disable',{})[0],200)

    def test_refresh_page_requires_login_and_only_renders_an_authenticated_page_token(self):
        status, _, headers = self.request('/location-update?device=phone', auth=False)
        self.assertEqual(status, 303)
        self.assertEqual(headers['Location'], '/login?location=phone')
        for device in ('phone', 'computer'):
            status, raw, headers = self.request('/location-update?device=' + device)
            self.assertEqual(status, 200)
            self.assertIn(self.server.token.encode(), raw)
            self.assertIn(b'id="location-update"', raw)
            self.assertIn(b'/user-location.js?v=', raw)
            self.assertNotIn('amap.com', headers['Content-Security-Policy'])
        self.assertEqual(self.request('/location-update?device=other')[0], 400)
        self.assertEqual(self.request('/location-update')[0], 200)
        self.assertEqual(self.request('/location-update.css')[0], 200)
        self.assertEqual(json.loads(self.request('/api/location')[1])['fix'], {})

    def test_login_retains_refresh_target_on_success_and_wrong_password(self):
        status, raw, _ = self.request('/login?location=phone', auth=False)
        self.assertEqual(status, 200)
        self.assertIn(b'name="location" value="phone"', raw)
        def login(password, location):
            conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
            conn.request('POST', '/login', urllib.parse.urlencode({'password': password, 'location': location}),
                         {'Content-Type': 'application/x-www-form-urlencoded'})
            response = conn.getresponse()
            result = response.status, response.read(), dict(response.getheaders())
            conn.close()
            return result
        status, raw, _ = login('wrong', 'computer')
        self.assertEqual(status, 401)
        self.assertIn(b'name="location" value="computer"', raw)
        for device, target in [('phone', '?device=phone'), ('computer', '?device=computer'), ('auto', '')]:
            status, _, headers = login('test-location-password', device)
            self.assertEqual(status, 303)
            self.assertEqual(headers['Location'], '/location-update' + target)
            self.assertIn('reminder_session=', headers['Set-Cookie'])
        status, raw, headers = login('test-location-password', 'https://evil.test/')
        self.assertEqual(headers['Location'], '/')

    def test_conversion_requires_existing_login_and_token_and_does_not_store_a_fix(self):
        body={'longitude':104.1,'latitude':30.5}
        result={'longitude':104.102,'latitude':30.498,'coordinate_system':'GCJ-02'}
        with patch('app.location_conversion.convert',return_value=result) as converter:
            self.assertEqual(self.request('/api/location/convert',body,auth=False)[0],401)
            self.assertEqual(self.request('/api/location/convert',body,token=False)[0],403)
            converter.assert_not_called()
            status,raw,_=self.request('/api/location/convert',body)
            self.assertEqual(status,200);self.assertEqual(json.loads(raw),result)
            converter.assert_called_once_with(self.server.store.path.parent,body)
        state=json.loads(self.request('/api/location')[1])
        self.assertEqual(state['fix'],{});self.assertEqual(state['computer']['fix'],{})

    def test_place_lookup_is_authenticated_and_does_not_store_a_fix(self):
        body={'longitude':104.1,'latitude':30.5}
        with patch('app.location_conversion.place',return_value={'label':'测试区示例路'}) as lookup:
            self.assertEqual(self.request('/api/location/place',body,auth=False)[0],401)
            self.assertEqual(self.request('/api/location/place',body,token=False)[0],403)
            lookup.assert_not_called()
            status,raw,_=self.request('/api/location/place',body)
            self.assertEqual(status,200);self.assertEqual(json.loads(raw)['label'],'测试区示例路')
        state=json.loads(self.request('/api/location')[1]);self.assertEqual(state['fix'],{});self.assertEqual(state['computer']['fix'],{})

    def test_computer_report_is_separate_and_old_phone_requests_remain_compatible(self):
        _,raw,_=self.request('/api/location/enable',{'device_id':OTHER,'device_kind':'computer'})
        self.assertTrue(json.loads(raw)['computer']['enabled'])
        body=fix(device_id=OTHER,source='amap-computer',observed_at=dt.datetime.now(STAMP.tzinfo).isoformat())
        status,raw,_=self.request('/api/location/report',body)
        self.assertEqual(status,200)
        state=json.loads(raw)
        self.assertTrue(state['computer']['usable']);self.assertFalse(state['enabled'])
        self.assertNotIn('area',state)
        self.assertEqual(self.request('/api/location/disable',{'device_kind':'computer'})[0],200)
        self.assertEqual(self.request('/api/location/enable',{'device_id':PHONE})[0],200)
        self.assertEqual(self.request('/api/location/disable',{})[0],200)

    def test_sdk_permissions_stay_in_separate_document_and_assets_are_available(self):
        status,raw,headers=self.request('/location-provider')
        self.assertEqual(status,200)
        self.assertIn('webapi.amap.com',headers['Content-Security-Policy'])
        self.assertIn('strict-origin',headers['Referrer-Policy'])
        self.assertEqual(self.request('/location-provider',auth=False)[0],303)
        for path in ['/user-location.js','/location-provider.js']:
            self.assertEqual(self.request(path)[0],200)
        _,raw,headers=self.request('/')
        self.assertIn(b'/user-location.js',raw)
        self.assertNotIn('amap.com',headers['Content-Security-Policy'])


if __name__=='__main__':unittest.main()
