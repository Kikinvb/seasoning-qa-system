"""Deployment settings shared by root and reverse-proxied installations."""
import os
import re


def base_path(value):
    value = value.rstrip('/')
    if value and not re.fullmatch(r'(?:/[A-Za-z0-9_-]+)+', value):
        raise ValueError('APP_BASE_PATH must be empty or contain slash-separated path segments')
    return value


APP_BASE_PATH = base_path(os.getenv('APP_BASE_PATH', ''))
COOKIE_PATH = APP_BASE_PATH + '/'
SESSION_COOKIE_NAME = 'seasoning_session' if APP_BASE_PATH else 'session'
COOKIE_SECURE = os.getenv('COOKIE_SECURE', 'false').lower() == 'true'
ALLOWED_HOSTS = list(dict.fromkeys(
    host.strip()
    for host in (os.getenv('ALLOWED_HOSTS', '127.0.0.1,localhost,[::1]') + ',' + os.getenv('INTERNAL_ALLOWED_HOSTS', '')).split(',')
    if host.strip()
))
