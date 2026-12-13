import contextlib
import unittest
from unittest.mock import patch

from starlette.requests import Request
from app import main
from app.auth import hash_password, token_hash
from app.deployment import base_path


class Connection:
    def transaction(self):
        return contextlib.nullcontext()

    def __init__(self):
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))
        return self

    def fetchone(self):
        return {'id': 'test-user', 'username': 'test', 'role': 'admin', 'password_hash': hash_password('test-password')}


class DeploymentTests(unittest.TestCase):
    def test_base_paths(self):
        self.assertEqual(base_path('/food/'), '/food')
        self.assertEqual(base_path('/'), '')
        for invalid in ['food', '//food', '/food/../other', '/food?x=1', '/food;other']:
            with self.assertRaises(ValueError):
                base_path(invalid)

    def test_login_and_logout_cookie_scope(self):
        for path, name, secure in [('/', 'session', False), ('/food/', 'seasoning_session', True)]:
            with self.subTest(path=path):
                conn = Connection()
                @contextlib.contextmanager
                def db():
                    yield conn
                with patch.object(main, 'db', db), patch.object(main, 'COOKIE_PATH', path), patch.object(main, 'SESSION_COOKIE_NAME', name), patch.object(main, 'COOKIE_SECURE', secure):
                    login = main.login(main.Credentials(username='test', password='test-password'))
                    cookie = login.headers['set-cookie']
                    self.assertTrue(cookie.startswith(name + '='))
                    self.assertIn('Path=' + path, cookie)
                    self.assertIn('HttpOnly', cookie)
                    self.assertEqual('Secure' in cookie, secure)
                    request = Request({'type': 'http', 'headers': [(b'cookie', (name + '=test-token').encode())]})
                    logout = main.logout(request)
                    self.assertEqual(conn.calls[-1][1], (token_hash('test-token'),))
                    self.assertIn('Path=' + path, logout.headers['set-cookie'])


if __name__ == '__main__':
    unittest.main()
