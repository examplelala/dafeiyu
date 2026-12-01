"""McDonald's real failure modes and task -> state -> delivery behavior, isolated DB."""
import copy
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mcd_check import DEFAULT_CONFIG, collect, notification, signature, is_beef, result_summary
from mcd_mcp import respond
from store import Store
from reminder_core.contracts import ExecutionResult
from reminder_core.executors import ExecutorRegistry, McdExecutor
from reminder_core.repository import TaskRepository
from reminder_core.scheduler import Scheduler
from reminder_core.task_service import TaskService
from reminder_core.worker import Worker
from reminder_core.manual_trigger import trigger_definition
from reminder_core.views import task_views

STAMP = dt.datetime(2026, 11, 24, 11, tzinfo=dt.timezone(dt.timedelta(hours=8)))
DEAL = {'code': 'meal', 'name': '牛肉三件套', 'beef': '双层吉士汉堡', 'price': 23.9,
        'components': ['双层吉士汉堡', '中薯条', '可乐中杯'], 'storeCode': 'one', 'store': '门店甲', 'distance': 600}


def collected(deals=None, stores=None):
    return {'deals': copy.deepcopy([DEAL] if deals is None else deals), 'alternatives': [], 'stores': [],
            'successful_stores': ['one'] if stores is None else stores, 'errors': [],
            'config': dict(DEFAULT_CONFIG), 'checked_at': STAMP.isoformat()}


class FakeClient:
    def __init__(self, extra=0, quote=2390, fail_detail=False):
        self.extra, self.cents, self.fail_detail = extra, quote, fail_detail
        self.calls = []

    def call(self, name, args):
        self.calls.append((name, args))
        if name == 'query-nearby-stores':
            return [{'storeCode': 'one', 'storeName': '门店甲', 'distance': 0, 'businessStatus': True},
                    {'storeCode': 'far', 'distance': 2000, 'businessStatus': True}]
        if name == 'query-meals':
            return {'meals': {'meal': {'name': '鸡肉起价套餐', 'currentPrice': 23.9, 'productType': 7}}}
        if name == 'query-meal-detail':
            if self.fail_detail:
                raise RuntimeError('详情超时')
            return {'rounds': [
                {'id': 1, 'quantity': 1, 'choices': [
                    {'code': 'chicken', 'name': '双层脆鸡堡', 'diffPrice': '+ ¥0'},
                    {'code': 'beef', 'name': '双层吉士汉堡', 'diffPrice': '+ ¥%s' % self.extra}]},
                {'id': 2, 'quantity': 1, 'choices': [{'code': 'fries', 'name': '中薯条', 'diffPrice': '+ ¥0'}]},
                {'id': 3, 'quantity': 1, 'choices': [{'code': 'cola', 'name': '可乐中杯', 'diffPrice': '+ ¥0'}]}]}
        if name == 'calculate-price':
            return {'price': self.cents, 'productList': [{'productCode': 'meal', 'quantity': 1, 'subtotal': self.cents}]}
        raise AssertionError(name)


class CollectTests(unittest.TestCase):
    def test_checks_selected_beef_and_sends_product_code_and_round_list(self):
        client = FakeClient()
        result = collect(client=client)
        self.assertEqual(result['deals'][0]['price'], 23.9)
        request = next(a for n, a in client.calls if n == 'calculate-price')
        item = request['items'][0]
        self.assertEqual(item['productCode'], 'meal')
        self.assertEqual(item['roundList'][0]['comboItemList'][0]['code'], 'beef')
        self.assertNotIn('code', item)
        self.assertEqual(len(result['stores']), 1)
        self.assertEqual(result['stores'][0]['distance'], 0)

    def test_chicken_base_price_is_not_beef_price(self):
        self.assertEqual(collect(client=FakeClient(extra=6))['deals'], [])
        self.assertFalse(is_beef('海陆双全堡'))
        self.assertFalse(is_beef('牛奶'))

    def test_zero_or_at_threshold_does_not_become_a_deal(self):
        for cents in (0, 2400, 2690):
            if cents == 0:
                with self.assertRaises(RuntimeError):
                    collect(client=FakeClient(quote=cents))
            else:
                self.assertEqual(collect(client=FakeClient(quote=cents))['deals'], [])

    def test_detail_failure_is_not_a_clean_empty_result(self):
        with self.assertRaises(RuntimeError):
            collect(client=FakeClient(fail_detail=True))

    def test_closed_and_empty_nearby_results_never_claim_price_checks(self):
        for rows, expected in [([], '未查到麦当劳门店'),
                ([{'storeCode':'closed','storeName':'闭店样本','distance':100,'businessStatus':False}], '当前均未营业')]:
            class ClosedClient(FakeClient):
                def call(self, name, args):
                    self.calls.append((name,args))
                    if name == 'query-nearby-stores':
                        return rows
                    raise AssertionError('closed stores must not fetch menus')
            client=ClosedClient();result=collect(client=client)
            self.assertIn(expected,result_summary(result))
            self.assertIn('未查询菜单或核价',result_summary(result))
            self.assertEqual([name for name,_ in client.calls],['query-nearby-stores'])

    def test_closed_stores_do_not_use_the_open_store_check_limit(self):
        class ClientWithClosedStores(FakeClient):
            def call(self, name, args):
                if name == 'query-nearby-stores':
                    self.calls.append((name,args))
                    return [{'storeCode':'closed-'+str(i),'storeName':'闭店样本','distance':i+1,'businessStatus':False}
                            for i in range(4)]+[{'storeCode':'one','storeName':'营业门店','distance':100,'businessStatus':True}]
                return super().call(name,args)
        result=collect(client=ClientWithClosedStores())
        self.assertEqual(result['successful_stores'],['one'])
        self.assertEqual(len(result['deals']),1)
        self.assertEqual(len(result['stores']),5)

    def test_mcp_rejects_write_tool_before_loading_credentials(self):
        def forbidden():
            raise AssertionError('must not contact remote')
        answer = respond({'id': 1, 'method': 'tools/call', 'params': {'name': 'create-order'}}, forbidden)
        self.assertIn('error', answer)


class DecisionTests(unittest.TestCase):
    def test_duplicate_store_and_persistent_deal_only_notify_once(self):
        other = {**DEAL, 'storeCode': 'two', 'store': '门店乙', 'distance': 800}
        first, state = notification(collected([DEAL, other], ['one', 'two']), {})
        self.assertTrue(first['hit'])
        self.assertEqual(len(first['new_deals']), 1)
        self.assertFalse(notification(collected([DEAL, other], ['one', 'two']), state)[0]['hit'])
        # The same offer appearing at a second store should not repeat the alert.
        _, original = notification(collected(), {})
        self.assertFalse(notification(collected([DEAL, other], ['one', 'two']), original)[0]['hit'])

    def test_repeated_and_partial_results_describe_the_observed_work(self):
        first,state=notification(collected(),{})
        repeated,_=notification(collected(),state)
        self.assertFalse(repeated['hit'])
        self.assertIn('查到 1 个',result_summary(repeated))
        self.assertIn('未出现新组合或更低价格',result_summary(repeated))
        partial=collected([]);partial['errors']=[{'store':'门店乙','error':'fixture timeout'}]
        self.assertIn('部分查询未完成',result_summary(partial))

    def test_price_reduction_disappearance_reappearance_and_unobserved_store(self):
        _, state = notification(collected(), {})
        lowered = {**DEAL, 'price': 22.9}
        result, state = notification(collected([lowered]), state)
        self.assertTrue(result['hit'])
        _, state = notification(collected(), state)
        self.assertFalse(notification(collected([lowered]), state)[0]['hit'])
        _, preserved = notification(collected([], []), state)
        self.assertEqual(preserved, state)
        _, gone = notification(collected([]), state)
        self.assertTrue(notification(collected(), gone)[0]['hit'])


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'test.sqlite3')
        self.repo = TaskRepository(self.store)
        self.service = TaskService(self.repo, lambda: STAMP)

    def task(self, notify=True):
        return self.service.create({'title': '牛肉优惠', 'action': 'mcd', 'notify': notify}, internal=True)

    def execute_task(self, result=None, notify=True):
        task = self.task(notify)
        executor = McdExecutor(lambda *a, **kw: result or collected())
        Worker(self.repo, self.service, ExecutorRegistry({'mcd': executor})).run_ready(limit=1, task_id=task['id'])
        return self.repo.get(task['id'])

    def deliveries(self):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM message_deliveries WHERE channel IN ('feishu','desktop')")]

    def test_end_to_end_hit_once_then_silent_and_no_hit_or_failure_silent(self):
        first = self.execute_task()
        self.assertEqual(first['status'], 'completed')
        self.assertTrue(first['result']['hit'])
        self.assertEqual(len(self.repo.rows('work_notifications')), 1)
        self.assertEqual(len(self.deliveries()), 2)
        self.assertFalse(self.execute_task()['result']['hit'])
        self.execute_task(collected([]))
        self.assertEqual(len(self.deliveries()), 2)
        task = self.task()
        with patch('mcd_check.collect', side_effect=RuntimeError('网络错误')):
            Worker(self.repo, self.service).run_ready(limit=1, task_id=task['id'])
        self.assertEqual(self.repo.get(task['id'])['status'], 'retry')
        self.assertEqual(len(self.deliveries()), 2)

    def test_manual_no_notification_does_not_consume_future_alert(self):
        self.execute_task(notify=False)
        self.assertEqual(self.deliveries(), [])
        self.assertTrue(self.execute_task()['result']['hit'])

    def test_cancelled_or_rolled_back_finish_does_not_consume_alert(self):
        task = self.task()
        claimed = self.repo.claim(STAMP, task['id'])
        self.service.cancel(task['id'])
        self.repo.finish(claimed, ExecutionResult(True, collected()), 'completed', stamp=STAMP)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mcd_deal_state').fetchone()[0], 0)
        task = self.task()
        claimed = self.repo.claim(STAMP, task['id'])
        with patch('reminder_core.repository.SqliteRunRepository.finish_in', side_effect=RuntimeError('disk')):
            with self.assertRaises(RuntimeError):
                self.repo.finish(claimed, ExecutionResult(True, collected()), 'completed', stamp=STAMP)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mcd_deal_state').fetchone()[0], 0)
        self.repo.finish(claimed, ExecutionResult(True, collected()), 'completed', stamp=STAMP)
        self.assertTrue(self.repo.get(task['id'])['result']['hit'])

    def test_schedule_is_idempotent_and_manual_trigger_is_read_only(self):
        before = STAMP.replace(hour=10, minute=0)
        plan = self.repo.create_mcd_schedule(stamp=before)
        self.assertEqual(plan, self.repo.create_mcd_schedule(stamp=before))
        self.assertEqual(self.repo.materialize_schedules(STAMP), 1)
        self.assertEqual(self.repo.materialize_schedules(STAMP), 0)
        task = self.repo.rows('work_tasks')[0]
        self.assertEqual((task['action'], task['notify'], task['max_attempts']), ('mcd', 1, 2))
        self.repo.cancel(task['id'], STAMP.isoformat())
        manual = trigger_definition(self.repo, 'schedule:' + plan['id'], 'manual-mcd', stamp=STAMP)
        self.assertFalse(manual['notify'])
        self.assertEqual(manual['params']['mcd'], DEFAULT_CONFIG)
        view = task_views(self.store)['definitions'][0]
        self.assertIn('麦当劳', view['description'])
        self.assertIn('静默', view['description'])


if __name__ == '__main__':
    unittest.main()
