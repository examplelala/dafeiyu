"""Reference-counted hide/show of the always-on-top desktop pet."""
from pathlib import Path
import sys
import threading
import unittest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'workbench')]
from app import routes


class FakePet:
    def __init__(self):
        self.display = 'desktop'
        self.calls = []

    def call(self, path, body=None):
        self.calls.append((path, body))
        if path.endswith('/config'):
            return {'main': {'pets': [{'id': 'main', 'display': self.display}]}}
        self.display = body['display']
        return {}


class PetDisplayTests(unittest.TestCase):
    def setUp(self):
        routes._pet_hides = 0
        routes._pet_display_before = None
        self.addCleanup(setattr, routes, '_pet_hides', 0)
        self.addCleanup(setattr, routes, '_pet_display_before', None)
        self.pet = FakePet()
        self.service = SimpleNamespace(pet=self.pet, lifecycle_lock=threading.RLock())

    def test_tank_hides_once_and_restores_original_mode(self):
        self.assertEqual(routes.pet_display(self.service, False), {'ok': True})
        self.assertEqual(self.pet.display, 'web')
        self.assertEqual(routes.pet_display(self.service, False), {'ok': True})
        self.assertEqual(routes.pet_display(self.service, True), {'ok': True})
        self.assertEqual(self.pet.display, 'web')  # one tank page is still open
        self.assertEqual(routes.pet_display(self.service, True), {'ok': True})
        self.assertEqual(self.pet.display, 'desktop')

    def test_restore_keeps_a_pet_the_user_already_hid(self):
        self.pet.display = 'none'
        routes.pet_display(self.service, False)
        routes.pet_display(self.service, True)
        self.assertEqual(self.pet.display, 'none')

    def test_offline_pet_service_returns_a_soft_failure(self):
        def boom(path, body=None):
            raise RuntimeError('offline')
        self.service.pet = SimpleNamespace(call=boom)
        self.assertEqual(routes.pet_display(self.service, False), {'ok': False})


if __name__ == '__main__':
    unittest.main()
