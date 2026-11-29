"""Offline auth-flow invariants; not a substitute for live Neko/CWA acceptance."""
import tempfile
import unittest
from pathlib import Path

from pilot_mcp.voice_auth import AttemptStore, resolve_language, sdk_auth_state, tenant_auth_file, TTL_SECONDS

TENANT1 = 't_' + '1' * 32
TENANT2 = 't_' + '2' * 32


class LanguageTests(unittest.TestCase):
    def test_ru_en_other_missing(self):
        self.assertEqual(resolve_language(locale='ru-RU'), 'ru')
        self.assertEqual(resolve_language(locale='en-US'), 'en')
        self.assertEqual(resolve_language(locale='de-DE'), 'en')
        self.assertEqual(resolve_language(locale=None), 'ru')

    def test_selected_precedence(self):
        self.assertEqual(resolve_language(selected='en', locale='ru-RU'), 'en')
        self.assertEqual(resolve_language(selected='ru', locale='de-DE'), 'ru')
        self.assertEqual(resolve_language(selected='invalid/locale', locale='en-US'), 'en')


class AttemptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = AttemptStore(Path(self.temp.name) / 'state.sqlite3')

    def tearDown(self):
        self.temp.cleanup()

    def test_one_use_claim_and_cookie_binding(self):
        a = self.store.create(TENANT1, 'ru', now=1000)
        b = self.store.claim(a['id'], a['token'], now=1001)
        self.assertIsNotNone(b)
        self.assertIsNone(self.store.claim(a['id'], a['token'], now=1002))
        self.assertIsNone(self.store.validate(a['id'], 'x' * 43, now=1002))
        self.assertEqual(self.store.validate(a['id'], b, now=1002)['tenant'], TENANT1)
        self.assertIsNone(self.store.validate(a['id'], b, now=1000 + TTL_SECONDS))
        self.store.finish(a['id'], 'AUTHORIZED', now=1003)
        self.assertIsNone(self.store.validate(a['id'], b, now=1004))

    def test_expired_and_superseded(self):
        a = self.store.create(TENANT1, 'ru', now=1000)
        self.assertIsNone(self.store.claim(a['id'], a['token'], now=1900))
        b = self.store.create(TENANT1, 'en', now=1001)
        self.assertIsNone(self.store.claim(a['id'], a['token'], now=1002))
        self.assertIsNotNone(self.store.claim(b['id'], b['token'], now=1002))

    def test_isolated_tenants(self):
        a = self.store.create(TENANT1, 'ru', now=1000)
        b = self.store.create(TENANT2, 'en', now=1000)
        self.assertIsNone(self.store.claim(a['id'], b['token'], now=1001))
        self.assertIsNone(self.store.claim(b['id'], a['token'], now=1001))
        self.assertIsNotNone(self.store.claim(a['id'], a['token'], now=1001))
        self.assertIsNotNone(self.store.claim(b['id'], b['token'], now=1001))
        self.assertEqual(len(self.store.active_for_tenant(TENANT1)), 1)
        self.assertEqual(len(self.store.active_for_tenant(TENANT2)), 1)

    def test_invalid_token_is_rejected_without_exception(self):
        a = self.store.create(TENANT1, 'ru', now=1000)
        self.assertIsNone(self.store.claim(a['id'], 'токен' * 10, now=1001))
        self.assertIsNone(self.store.validate(a['id'], 'токен' * 10, now=1001))

    def test_sdk_missing_auth_is_not_authorized(self):
        self.assertEqual(sdk_auth_state(Path(self.temp.name) / 'absent.json'), 'AUTH_REQUIRED')
        self.assertEqual(tenant_auth_file(Path(self.temp.name), TENANT1).name, 'auth.json')
        with self.assertRaises(ValueError):
            tenant_auth_file(Path(self.temp.name), '../escape')


if __name__ == '__main__':
    unittest.main()
