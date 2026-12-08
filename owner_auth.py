"""Single-owner authentication. Run this file to generate a password hash."""
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections import deque
from getpass import getpass
from http.cookies import CookieError, SimpleCookie

COOKIE = '__Host-todlrs_owner'
SESSION_SECONDS = 8 * 60 * 60
ITERATIONS = 600_000
ENCODED_HASH = re.compile(r'pbkdf2-sha256\$([0-9a-f]{32})\$([0-9a-f]{64})')


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), salt, ITERATIONS)


def generate_hash(password):
    salt = secrets.token_bytes(16)
    return f'pbkdf2-sha256${salt.hex()}${password_digest(password, salt).hex()}'


class OwnerAuth:
    def __init__(self, saved_hash):
        match = ENCODED_HASH.fullmatch(saved_hash)
        self.credentials = tuple(bytes.fromhex(part) for part in match.groups()) if match else None
        self.lock = threading.Lock()
        self.attempts = deque()
        self.session = None

    def sign_in(self, password):
        if not self.credentials:
            return 503, 'Owner login has not been configured.'
        with self.lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 8:
                return 429, 'Too many login attempts. Try again in a minute.'
            self.attempts.append(now)
            salt, expected = self.credentials
            if not isinstance(password, str) or not 1 <= len(password) <= 256:
                return 401, 'Incorrect password.'
            if not hmac.compare_digest(password_digest(password, salt), expected):
                return 401, 'Incorrect password.'
            token = secrets.token_urlsafe(32)
            self.session = (hashlib.sha256(token.encode()).digest(), now + SESSION_SECONDS)
            self.attempts.clear()
            return 200, token

    def _valid(self, header):
        try:
            cookie = SimpleCookie(header).get(COOKIE)
        except CookieError:
            return False
        if not self.session or not cookie:
            return False
        digest, expires = self.session
        return time.monotonic() < expires and hmac.compare_digest(
            hashlib.sha256(cookie.value.encode()).digest(), digest)

    def authorized(self, header):
        with self.lock:
            return self._valid(header)

    def sign_out(self, header):
        with self.lock:
            if self._valid(header):
                self.session = None


def session_cookie(token='', age=0):
    return f'{COOKIE}={token}; Max-Age={age}; Path=/; HttpOnly; Secure; SameSite=Strict'


if __name__ == '__main__':
    if not os.isatty(0):
        raise SystemExit('Run this command in a private terminal.')
    password = getpass('Choose your Todlrs owner password: ')
    if not 14 <= len(password) <= 256:
        raise SystemExit('Use a password between 14 and 256 characters.')
    if password != getpass('Confirm your password: '):
        raise SystemExit('Passwords did not match.')
    print(generate_hash(password))
