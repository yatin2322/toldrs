"""Todlrs preview server. Start with python server.py."""
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from threading import Thread
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from base64 import b64encode

import catalog_store
import order_notifications
from owner_auth import OwnerAuth, SESSION_SECONDS, session_cookie
from storefront import CATALOG, CONFIG, INFORMATION, ORIGIN, render, robots, sitemap

ROOT = Path(__file__).resolve().parent
SHIPPING = json.loads((ROOT / 'public' / 'shipping.json').read_text())
DB = Path(os.environ.get('SHOP_DATABASE', ROOT / 'data' / 'shop.sqlite3'))
owner_hash = os.environ.get('SHOP_ADMIN_PASSWORD_HASH', '')
owner_hash_file = os.environ.get('SHOP_ADMIN_PASSWORD_HASH_FILE')
if not owner_hash and owner_hash_file:
    owner_hash = Path(owner_hash_file).read_text().strip()
OWNER = OwnerAuth(owner_hash)
KEY = os.environ.get('RAZORPAY_KEY_ID', '')
SECRET = os.environ.get('RAZORPAY_KEY_SECRET', '')
WEBHOOK = os.environ.get('RAZORPAY_WEBHOOK_SECRET', '')
PAYMENT_MODE = os.environ.get('RAZORPAY_MODE', 'test')
ONLINE = (PAYMENT_MODE in ('test', 'live') and KEY.startswith(f'rzp_{PAYMENT_MODE}_')
          and bool(SECRET and WEBHOOK) and (PAYMENT_MODE == 'test' or bool(ORIGIN)))
PENDING_PAYMENT = ('payment_creating', 'payment_pending')
PROVIDER_LINK_ID = re.compile(r'plink_[A-Za-z0-9]+')
FULFILLMENT = {'cod_received': 'packing', 'paid': 'packing', 'packing': 'dispatched', 'dispatched': 'delivered'}
ORDER_ID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')


class ShopError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


@contextmanager
def database(write=False):
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        if write:
            conn.execute('BEGIN IMMEDIATE')
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def setup():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with database() as conn:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS inventory (
                sku TEXT PRIMARY KEY, available INTEGER NOT NULL CHECK (available >= 0)
            );
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY, request TEXT NOT NULL, total INTEGER NOT NULL,
                state TEXT NOT NULL, method TEXT NOT NULL, created INTEGER NOT NULL,
                provider_id TEXT, payment_url TEXT
            );
        """)
        conn.execute("""CREATE TABLE IF NOT EXISTS subscribers (
            email TEXT PRIMARY KEY, created INTEGER NOT NULL
        )""")
        columns = {column['name'] for column in conn.execute('PRAGMA table_info(orders)')}
        if 'payment_mode' not in columns:
            conn.execute("ALTER TABLE orders ADD COLUMN payment_mode TEXT NOT NULL DEFAULT 'test'")
        if 'payment_checked' not in columns:
            conn.execute('ALTER TABLE orders ADD COLUMN payment_checked INTEGER NOT NULL DEFAULT 0')
        conn.execute('''CREATE TABLE IF NOT EXISTS contact_messages (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL,
            message TEXT NOT NULL, created INTEGER NOT NULL
        )''')
        conn.execute('CREATE TABLE IF NOT EXISTS storefront_settings (id INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        catalog_store.setup_catalog(conn, CATALOG)
        order_notifications.setup(conn)


def storefront_settings():
    with database() as conn:
        row = conn.execute('SELECT data FROM storefront_settings WHERE id = 1').fetchone()
    if row:
        return json.loads(row['data'])
    return {
        'title': CONFIG['title'], 'description': CONFIG['description'],
        'hero': {key: CONFIG['hero'][key] for key in ('title', 'accent', 'description')},
        'headings': {section['id']: section['title'] for section in CONFIG['sections']},
        'section_order': [section['id'] for section in CONFIG['sections']],
    }


def update_storefront(data):
    def text_field(source, key, length):
        value = source.get(key) if isinstance(source, dict) else None
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= length:
            raise ShopError(400, f'Provide a valid {key} value (up to {length} characters).')
        return value.strip()

    section_ids = [section['id'] for section in CONFIG['sections']]
    order = data.get('section_order')
    if not isinstance(order, list) or len(order) != len(section_ids) or any(section_id not in order for section_id in section_ids):
        raise ShopError(400, 'Include each homepage section once.')
    settings = {
        'title': text_field(data, 'title', 90), 'description': text_field(data, 'description', 220),
        'hero': {key: text_field(data.get('hero'), key, limit)
                 for key, limit in (('title', 26), ('accent', 26), ('description', 155))},
        'headings': {key: text_field(data.get('headings'), key, 60) for key in section_ids},
        'section_order': order,
    }
    with database(write=True) as conn:
        conn.execute('INSERT OR REPLACE INTO storefront_settings VALUES (1, ?)', (json.dumps(settings),))
    return settings


def stock():
    with database() as conn:
        published = catalog_store.prices(conn)
        return {row['sku']: row['available'] for row in conn.execute('SELECT sku, available FROM inventory')
                if row['sku'] in published}


def live_products():
    with database() as conn:
        return catalog_store.documents(conn)


def parse_order(data):
    def field(name, minimum, maximum):
        value = data.get(name)
        if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
            raise ShopError(400, 'Check your delivery details.')
        return value.strip()

    order_id = field('id', 36, 36)
    phone, pin = field('phone', 13, 13), field('pin', 6, 6)
    if not ORDER_ID.fullmatch(order_id) or not re.fullmatch(r'\+91[0-9]{10}', phone) or not re.fullmatch(r'[1-9][0-9]{5}', pin):
        raise ShopError(400, 'Check your phone number and PIN code.')
    method = data.get('payment_method')
    if method not in ('cod', 'razorpay') or (method == 'razorpay' and not ONLINE):
        raise ShopError(400, 'This payment method is unavailable.')
    items = data.get('items')
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise ShopError(400, 'Choose at least one product.')
    units = {}
    for item in items:
        if not isinstance(item, dict):
            raise ShopError(400, 'Invalid cart item.')
        sku, quantity = item.get('id'), item.get('units')
        if not isinstance(sku, str) or sku in units or type(quantity) is not int or not 1 <= quantity <= 99:
            raise ShopError(400, 'Invalid cart quantity.')
        units[sku] = quantity
    details = {'name': field('name', 2, 100), 'address': field('address', 8, 500),
               'phone': phone, 'pin': pin, 'items': units}
    email = data.get('email')
    if email is not None:
        if not isinstance(email, str) or len(email) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", email.strip()):
            raise ShopError(400, 'Enter a valid email address for order updates.')
        details['email'] = email.strip()
    coupon = data.get('coupon', '')
    if coupon not in ('', 'PLAY10'):
        raise ShopError(400, 'This coupon is unavailable.')
    state = data.get('state')
    if state is not None:
        if state not in SHIPPING['states']:
            raise ShopError(400, 'Select your delivery state or union territory.')
        details['state'] = state
    details['coupon'] = coupon
    return order_id, method, details


def release(conn, order, state):
    conn.execute('UPDATE orders SET state = ? WHERE id = ?', (state, order['id']))
    conn.executemany('UPDATE inventory SET available = available + ? WHERE sku = ?',
                     ((units, sku) for sku, units in json.loads(order['request'])['items'].items()))


def order_result(order):
    can_pay = ONLINE and order['payment_mode'] == PAYMENT_MODE and order['state'] in PENDING_PAYMENT
    return {'ok': True, 'id': order['id'], 'status': order['state'], 'total': order['total'],
            'payment_url': order['payment_url'] if can_pay else None, 'can_refresh_payment': can_pay,
            'can_manage': order['method'] == 'cod' and order['state'] == 'cod_received'}


def order_total(subtotal, state, coupon):
    discount = subtotal // 10 if coupon == 'PLAY10' else 0
    rate = SHIPPING['within_state'] if state == SHIPPING['origin'] else SHIPPING['interstate']
    shipping = 0 if subtotal >= SHIPPING['free_from'] * 100 else rate * 100
    return subtotal - discount + shipping


def checkout_fingerprint(details):
    payload = {key: value for key, value in details.items() if key not in ('lines', 'checkout_fingerprint')}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def place_order(data):
    order_id, method, details = parse_order(data)
    with database(write=True) as conn:
        existing = conn.execute('SELECT * FROM orders WHERE id = ?', (order_id,)).fetchone()
        if existing:
            original = json.loads(existing['request'])
            fingerprint = original.get('checkout_fingerprint') or checkout_fingerprint(original)
            if fingerprint != checkout_fingerprint(details) or existing['method'] != method:
                raise ShopError(409, 'This order reference already belongs to another checkout.')
            return order_result(existing)
        if 'state' not in details:
            raise ShopError(400, 'Select your delivery state or union territory.')
        products = catalog_store.prices(conn)
        if not details['items'].keys() <= products.keys():
            raise ShopError(409, 'A product in your bag is no longer available. Refresh the shop.')
        subtotal = sum(products[sku][1] * units for sku, units in details['items'].items())
        total = order_total(subtotal, details['state'], details['coupon'])
        if 'expected_total' in data and (type(data['expected_total']) is not int or data['expected_total'] != total):
            raise ShopError(409, 'Your order total has changed. Refresh the shop and check your bag.')
        details['lines'] = {sku: {'name': products[sku][0], 'unit_price': products[sku][1]} for sku in details['items']}
        for sku, units in details['items'].items():
            result = conn.execute(
                'UPDATE inventory SET available = available - ? WHERE sku = ? AND available >= ?',
                (units, sku, units))
            if result.rowcount != 1:
                raise ShopError(409, f'{products[sku][0]} has insufficient stock. Update your bag and try again.')
        conn.execute('''INSERT INTO orders(id, request, total, state, method, created, payment_mode)
                        VALUES (?, ?, ?, ?, ?, ?, ?)''',
                     (order_id, json.dumps(details, sort_keys=True), total, 'cod_received' if method == 'cod' else 'payment_creating',
                      method, int(time.time()), PAYMENT_MODE))
        if method == 'cod':
            order_notifications.enqueue(conn, order_id, details, total, 'confirmed', ORIGIN)
    if method == 'razorpay':
        create_payment(order_id, total)
    with database() as conn:
        return order_result(conn.execute('SELECT * FROM orders WHERE id = ?', (order_id,)).fetchone())


def manage_order(reference, data):
    phone, action = data.get('phone'), data.get('action')
    if not isinstance(phone, str) or not re.fullmatch(r'\+91[0-9]{10}', phone):
        raise ShopError(400, 'Enter the mobile number used at checkout.')
    with database(write=action != 'inspect') as conn:
        order = conn.execute('SELECT * FROM orders WHERE id = ?', (reference,)).fetchone()
        details = json.loads(order['request']) if order else {}
        if not order or not hmac.compare_digest(details['phone'], phone):
            raise ShopError(404, 'The order reference and mobile number did not match.')
        if action == 'cancel' and order['state'] == 'cancelled' and order['method'] == 'cod':
            return order_result(order)
        if order['method'] != 'cod' or order['state'] != 'cod_received':
            raise ShopError(409, 'This order needs help from customer support to make changes.')
        revision = hashlib.sha256(order['request'].encode()).hexdigest()
        saved_items = details['items']
        lines = details.get('lines', {})
        if action == 'inspect':
            return {'revision': revision, 'state': details.get('state', ''), 'total': order['total'],
                    'items': [{'id': sku, 'name': lines[sku]['name'], 'units': units}
                              for sku, units in saved_items.items()] if lines else []}
        if action == 'cancel':
            release(conn, order, 'cancelled')
            order_notifications.enqueue(conn, reference, details, order['total'], 'cancelled', ORIGIN)
        elif action == 'edit':
            if data.get('revision') != revision:
                raise ShopError(409, 'The order changed. Check its latest details before editing again.')
            details.setdefault('checkout_fingerprint', checkout_fingerprint(details))
            state = data.get('state') or details.get('state')
            address, pin = data.get('address', ''), data.get('pin', '')
            if not isinstance(address, str) or not isinstance(pin, str):
                raise ShopError(400, 'Check the delivery address and PIN code.')
            address, pin = address.strip(), pin.strip()
            if address or pin or state != details.get('state'):
                if not 8 <= len(address) <= 500 or not re.fullmatch(r'[1-9][0-9]{5}', pin) or state not in SHIPPING['states']:
                    raise ShopError(400, 'Enter the new address, delivery state and six-digit PIN together.')
                if not lines and state != details.get('state'):
                    raise ShopError(400, 'Contact support to change the delivery state on an older order.')
                details.update(address=address, pin=pin, state=state)
            items = data.get('items', saved_items)
            if (not isinstance(items, dict) or items.keys() != saved_items.keys()
                    or any(type(units) is not int or not 0 <= units <= 99 for units in items.values())
                    or not any(items.values())):
                raise ShopError(400, 'Keep at least one item, or cancel the order instead.')
            if items != saved_items and not lines:
                raise ShopError(409, 'Contact support to change items on an older order.')
            allowed_products = catalog_store.prices(conn)
            for sku, units in items.items():
                increase = units - saved_items[sku]
                if not increase:
                    continue
                if increase > 0 and sku not in allowed_products:
                    raise ShopError(409, 'One of the products is no longer available for additional units.')
                update = conn.execute('UPDATE inventory SET available = available - ? WHERE sku = ? AND available >= ?',
                                      (increase, sku, max(0, increase)))
                if update.rowcount != 1:
                    raise ShopError(409, 'There is insufficient stock for the requested quantity.')
            details['items'] = {sku: units for sku, units in items.items() if units}
            total = order['total']
            if lines:
                subtotal = sum(lines[sku]['unit_price'] * units for sku, units in items.items())
                total = order_total(subtotal, state, details.get('coupon'))
            serialized = json.dumps(details, sort_keys=True)
            conn.execute('UPDATE orders SET request = ?, total = ? WHERE id = ?', (serialized, total, reference))
            if checkout_fingerprint(json.loads(order['request'])) != checkout_fingerprint(details):
                key = 'updated:' + hashlib.sha256(order['request'].encode() + serialized.encode()).hexdigest()
                order_notifications.enqueue(conn, reference, details, total, 'updated', ORIGIN, key)
        else:
            raise ShopError(400, 'Choose a valid order action.')
        return order_result(conn.execute('SELECT * FROM orders WHERE id = ?', (reference,)).fetchone())


def submit_feedback(reference, data):
    phone, rating, comment = data.get('phone'), data.get('rating'), data.get('comment', '')
    if not isinstance(phone, str) or not re.fullmatch(r'\+91[0-9]{10}', phone):
        raise ShopError(400, 'Enter the mobile number used at checkout.')
    if type(rating) is not int or not 1 <= rating <= 5 or not isinstance(comment, str) or len(comment) > 1500:
        raise ShopError(400, 'Choose a rating from 1 to 5 and enter up to 1,500 characters.')
    with database(write=True) as conn:
        order = conn.execute('SELECT request, state FROM orders WHERE id = ?', (reference,)).fetchone()
        if not order or not hmac.compare_digest(json.loads(order['request'])['phone'], phone):
            raise ShopError(404, 'The order reference and mobile number did not match.')
        if order['state'] != 'delivered':
            raise ShopError(409, 'Feedback opens after your order is delivered.')
        conn.execute('INSERT OR IGNORE INTO order_feedback VALUES (?, ?, ?, ?)',
                     (reference, rating, comment.strip(), int(time.time())))
    return {'ok': True}


def razorpay_request(path, payload=None):
    credentials = b64encode(f'{KEY}:{SECRET}'.encode()).decode()
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request('https://api.razorpay.com/v1/payment_links' + path, body,
                      {'Authorization': 'Basic ' + credentials, 'Content-Type': 'application/json'})
    with urlopen(request, timeout=12) as response:
        return json.load(response)


def payment_link_url(link):
    value = link.get('short_url', '')
    if not isinstance(value, str) or any(char.isspace() or char == chr(92) for char in value):
        return None
    url = urlsplit(value)
    if url.scheme == 'https' and url.netloc in ('rzp.io', 'razorpay.com', 'pay.razorpay.com'):
        return value
    return None


def create_payment(order_id, total):
    payload = {'amount': total, 'currency': 'INR', 'reference_id': order_id,
               'description': 'Todlrs order', 'accept_partial': False,
               'expire_by': int(time.time()) + 1800}
    if ORIGIN:
        payload.update(callback_url=ORIGIN + '/payment-return', callback_method='get')
    try:
        link = razorpay_request('', payload)
        if isinstance(link, dict) and link.get('reference_id') == order_id:
            apply_payment(link)
    except HTTPError as error:
        if error.code in (400, 401, 403, 422):
            with database(write=True) as conn:
                order = conn.execute('SELECT * FROM orders WHERE id = ?', (order_id,)).fetchone()
                if order['state'] == 'payment_creating':
                    release(conn, order, 'payment_failed')
        # Other responses can occur after the link was created. Tracking can recover it.
    except (OSError, ValueError, KeyError, ShopError):
        # Retain the reference and stock until Razorpay confirms the outcome.
        pass


def apply_payment(link, event=None):
    if not isinstance(link, dict):
        raise ShopError(400, 'Invalid Razorpay payment link.')
    reference = link.get('reference_id')
    link_id = link.get('id')
    if not isinstance(reference, str) or not ORDER_ID.fullmatch(reference):
        return
    if not isinstance(link_id, str) or not PROVIDER_LINK_ID.fullmatch(link_id):
        raise ShopError(400, 'Invalid Razorpay payment link.')
    link_status = link.get('status')
    expected_status = {'payment_link.paid': 'paid', 'payment_link.expired': 'expired',
                       'payment_link.cancelled': 'cancelled'}
    if event and link_status != expected_status[event]:
        raise ShopError(400, 'Razorpay payment status did not match the event.')
    with database(write=True) as conn:
        order = conn.execute('SELECT * FROM orders WHERE id = ?', (reference,)).fetchone()
        if not order or order['method'] != 'razorpay' or order['payment_mode'] != PAYMENT_MODE:
            return
        if ((order['provider_id'] and order['provider_id'] != link_id)
                or link.get('amount') != order['total'] or link.get('currency') != 'INR'):
            raise ShopError(400, 'Payment link does not match this order.')
        if order['state'] not in PENDING_PAYMENT:
            return
        if link_status == 'paid':
            if link.get('amount_paid') != order['total']:
                raise ShopError(400, 'Full payment was not verified.')
            conn.execute("UPDATE orders SET state = 'paid', provider_id = ? WHERE id = ?", (link_id, reference))
            order_notifications.enqueue(conn, reference, json.loads(order['request']), order['total'], 'paid', ORIGIN)
        elif link_status in ('expired', 'cancelled'):
            if link.get('amount_paid') != 0:
                raise ShopError(400, 'Payment requires reconciliation.')
            release(conn, order, 'payment_expired' if link_status == 'expired' else 'payment_cancelled')
        elif link_status in ('created', 'partially_paid'):
            url = payment_link_url(link)
            if url:
                conn.execute('''UPDATE orders SET provider_id = ?, payment_url = ?, state = 'payment_pending'
                                WHERE id = ?''', (link_id, url, reference))


def refresh_payment(reference):
    with database(write=True) as conn:
        order = conn.execute('SELECT * FROM orders WHERE id = ?', (reference,)).fetchone()
        if not order:
            raise ShopError(404, 'Order not found. Check your reference.')
        now = int(time.time())
        if not order_result(order)['can_refresh_payment'] or now - order['payment_checked'] < 12:
            return order_result(order)
        conn.execute('UPDATE orders SET payment_checked = ? WHERE id = ?', (now, reference))
    try:
        provider_id = order['provider_id']
        if provider_id and PROVIDER_LINK_ID.fullmatch(provider_id):
            links = [razorpay_request('/' + provider_id)]
        else:
            query = urlencode({'reference_id': reference})
            links = razorpay_request('?' + query).get('payment_links', [])
        matches = [link for link in links if isinstance(link, dict) and link.get('reference_id') == reference]
        if len(matches) == 1:
            apply_payment(matches[0])
    except (OSError, ValueError, KeyError, ShopError):
        raise ShopError(502, 'Razorpay status is temporarily unavailable. Try again shortly.')
    with database() as conn:
        return order_result(conn.execute('SELECT * FROM orders WHERE id = ?', (reference,)).fetchone())


def handle_payment(raw, signature):
    if not ONLINE:
        raise ShopError(404, 'Online payments are disabled.')
    expected = hmac.new(WEBHOOK.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise ShopError(401, 'Invalid webhook signature.')
    payload = json.loads(raw)
    event = payload.get('event')
    if event in ('payment_link.paid', 'payment_link.expired', 'payment_link.cancelled'):
        apply_payment(payload['payload']['payment_link']['entity'], event)


class Handler(SimpleHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        # Callback query strings may contain a Razorpay signature.
        self.log_message('"%s %s %s" %s %s', self.command, urlsplit(self.path).path,
                         self.request_version, code, size)

    def list_directory(self, path):
        self.send_error(404)
        return None

    def output(self, data, status=200, cookie=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if cookie is not None:
            self.send_header('Set-Cookie', cookie)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def storefront_response(self, body, content_type):
        data = body.encode()
        self.send_response(200)
        self.send_header('Content-Type', content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-cache')
        if not ORIGIN:
            self.send_header('X-Robots-Tag', 'noindex, nofollow')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def end_headers(self):
        path = urlsplit(self.path).path
        if Path(self.translate_path(path)).resolve().is_relative_to(ROOT / 'public' / 'admin'):
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Robots-Tag', 'noindex, nofollow')
            self.send_header('X-Frame-Options', 'DENY')
        elif path.startswith('/assets/'):
            self.send_header('Cache-Control', 'public, max-age=3600')
        super().end_headers()

    def storefront_route(self, path):
        if path == '/robots.txt':
            self.storefront_response(robots(), 'text/plain')
        elif path == '/sitemap.xml':
            if ORIGIN:
                self.storefront_response(sitemap(live_products()), 'application/xml')
            else:
                self.send_error(404)
        else:
            clean = '/' if path == '/index.html' else (path.rstrip('/') or '/')
            page = render(clean, stock() if ORIGIN and clean.startswith('/products/') else None,
                          storefront_settings() if clean == '/' else None, live_products())
            if page is None:
                self.send_error(404)
            else:
                self.storefront_response(page, 'text/html')

    def do_HEAD(self):
        path = urlsplit(self.path).path
        if path.startswith('/product-photos/'):
            self.product_photo(path)
        elif path == '/catalog.json':
            self.output(live_products())
        elif self.is_storefront(path):
            self.storefront_route(path)
        else:
            super().do_HEAD()

    @staticmethod
    def is_storefront(path):
        return (path in ('/', '/index.html', '/robots.txt', '/sitemap.xml') or path.rstrip('/') in INFORMATION
                or path.startswith(('/products/', '/collections/')))

    def admin_authorized(self):
        return OWNER.authorized(self.headers.get('Cookie', ''))

    def send_head(self):
        admin_root = ROOT / 'public' / 'admin'
        target = Path(self.translate_path(self.path)).resolve()
        if target.is_relative_to(admin_root):
            login_files = (admin_root / 'login.html', admin_root / 'login.js')
            if target not in login_files and not self.admin_authorized():
                self.send_response(303)
                self.send_header('Location', '/admin/login.html')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return None
        return super().send_head()

    def product_photo(self, path):
        photo_id = path.removeprefix('/product-photos/').removesuffix('.webp')
        if not re.fullmatch(r'[a-f0-9]{32}', photo_id) or not path.endswith('.webp'):
            self.send_error(404)
            return
        with database() as conn:
            photo = catalog_store.public_photo(conn, photo_id, self.admin_authorized())
        if photo is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'image/webp')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'private, no-cache')
        self.send_header('Content-Length', str(len(photo)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(photo)

    def do_GET(self):
        path = urlsplit(self.path).path
        if self.is_storefront(path):
            self.storefront_route(path)
        elif path == '/catalog.json':
            self.output(live_products())
        elif path.startswith('/product-photos/'):
            self.product_photo(path)
        elif path == '/api/inventory':
            self.output({'stock': stock(), 'online': ONLINE, 'payment_mode': PAYMENT_MODE if ONLINE else None})
        elif path == '/payment-return':
            query = parse_qs(urlsplit(self.path).query)
            reference = query.get('razorpay_payment_link_reference_id', [''])[0]
            target = '/?' + urlencode({'order': reference}) if ORDER_ID.fullmatch(reference) else '/'
            self.send_response(303)
            self.send_header('Location', target)
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
        elif path.startswith('/api/orders/'):
            reference = path.removeprefix('/api/orders/')
            if ORDER_ID.fullmatch(reference):
                with database() as conn:
                    order = conn.execute('SELECT * FROM orders WHERE id = ?', (reference,)).fetchone()
                if order:
                    self.output(order_result(order))
                    return
            self.output({'error': 'Order not found. Check your reference.'}, 404)
        elif path == '/api/inventory/events':
            self.inventory_stream()
        elif path.startswith('/api/admin/') and not self.admin_authorized():
            self.output({'error': 'Sign in as the store owner.'}, 401)
        elif path == '/api/admin/catalog':
            with database() as conn:
                products = catalog_store.documents(conn, published_only=False)
                quantities = dict(conn.execute('SELECT sku, available FROM inventory').fetchall())
            self.output({'products': products, 'stock': quantities, 'departments': catalog_store.DEPARTMENTS,
                         'collections': catalog_store.TOY_COLLECTIONS})
        elif path == '/api/admin/feedback':
            with database() as conn:
                feedback = [dict(row) for row in conn.execute('SELECT * FROM order_feedback ORDER BY created DESC LIMIT 100')]
                notifications = [dict(row) for row in conn.execute(
                    '''SELECT channel, COUNT(*) AS total,
                       COUNT(accepted_at) AS accepted,
                       SUM(CASE WHEN accepted_at IS NULL AND attempts >= ? THEN 1 ELSE 0 END) AS failed
                       FROM order_notifications GROUP BY channel''', (order_notifications.RETRY_LIMIT,))]
            self.output({'feedback': feedback, 'channels': order_notifications.configured(), 'notifications': notifications})
        elif path == '/api/admin/contact':
            with database() as conn:
                rows = conn.execute('SELECT name, email, message, created FROM contact_messages ORDER BY id DESC LIMIT 100')
                messages = [dict(row) for row in rows]
            self.output({'messages': messages})
        elif path == '/api/admin/storefront':
            self.output(storefront_settings())
        elif path == '/api/admin/orders':
            with database() as conn:
                rows = conn.execute('SELECT id, total, state, method, created, request FROM orders ORDER BY created DESC LIMIT 100').fetchall()
            self.output({'orders': [{**dict(row), 'request': json.loads(row['request'])} for row in rows]})
        elif path.startswith('/api/'):
            self.output({'error': 'Unknown endpoint.'}, 404)
        else:
            super().do_GET()

    def inventory_stream(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache, no-transform')
        self.send_header('X-Accel-Buffering', 'no')
        self.end_headers()
        self.connection.settimeout(10)
        previous = None
        try:
            for _ in range(25):
                current = stock()
                message = 'data: ' + json.dumps(current) if current != previous else ': heartbeat'
                self.wfile.write((message + '\n\n').encode())
                self.wfile.flush()
                previous = current
                time.sleep(1)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def do_POST(self):
        try:
            if self.headers.get_content_type() != 'application/json':
                raise ShopError(415, 'Send JSON.')
            path = urlsplit(self.path).path
            if path == '/api/admin/catalog' and not self.admin_authorized():
                raise ShopError(401, 'Sign in as the store owner.')
            limit = 12 * 1024 * 1024 if path == '/api/admin/catalog' else 16384
            length = int(self.headers.get('Content-Length', '0'))
            if not 1 <= length <= limit:
                raise ShopError(413, 'Invalid request size.')
            self.connection.settimeout(10)
            raw = self.rfile.read(length)
            if path == '/api/payments/razorpay/webhook':
                handle_payment(raw, self.headers.get('X-Razorpay-Signature', ''))
                self.output({'ok': True})
                return
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ShopError(400, 'Invalid request.')
            if path == '/api/admin/login':
                status, result = OWNER.sign_in(data.get('password'))
                if status == 200:
                    self.output({'ok': True}, cookie=session_cookie(result, SESSION_SECONDS))
                else:
                    self.output({'error': result}, status)
                return
            if path.startswith('/api/admin/') and not self.admin_authorized():
                raise ShopError(401, 'Sign in as the store owner.')
            if path == '/api/admin/logout':
                OWNER.sign_out(self.headers.get('Cookie', ''))
                self.output({'ok': True}, cookie=session_cookie())
                return
            if path == '/api/orders':
                self.output(place_order(data))
            elif path.startswith('/api/orders/') and path.endswith('/feedback'):
                reference = path.removeprefix('/api/orders/').removesuffix('/feedback')
                if not ORDER_ID.fullmatch(reference):
                    raise ShopError(404, 'Order not found. Check your reference.')
                self.output(submit_feedback(reference, data))
            elif path.startswith('/api/orders/') and path.endswith('/manage'):
                reference = path.removeprefix('/api/orders/').removesuffix('/manage')
                if not ORDER_ID.fullmatch(reference):
                    raise ShopError(404, 'Order not found. Check your reference.')
                self.output(manage_order(reference, data))
            elif path.startswith('/api/orders/') and path.endswith('/refresh-payment'):
                reference = path.removeprefix('/api/orders/').removesuffix('/refresh-payment')
                if not ORDER_ID.fullmatch(reference):
                    raise ShopError(404, 'Order not found. Check your reference.')
                self.output(refresh_payment(reference))
            elif path == '/api/contact':
                values = []
                for key, limit in (('name', 100), ('email', 254), ('message', 2000)):
                    value = data.get(key)
                    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
                        raise ShopError(400, 'Check your name, email and message.')
                    values.append(value.strip())
                if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', values[1]):
                    raise ShopError(400, 'Enter a valid email address.')
                with database(write=True) as conn:
                    conn.execute('INSERT INTO contact_messages(name, email, message, created) VALUES (?, ?, ?, ?)',
                                 (*values, int(time.time())))
                self.output({'ok': True}, 201)
            elif path == '/api/newsletter':
                email = data.get('email')
                if not isinstance(email, str) or len(email) > 254 or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
                    raise ShopError(400, 'Enter a valid email address.')
                with database(write=True) as conn:
                    conn.execute('INSERT OR IGNORE INTO subscribers VALUES (?, ?)', (email.lower(), int(time.time())))
                self.output({'coupon': 'PLAY10'})
            elif path == '/api/admin/catalog':
                product, published, images = catalog_store.prepare(data)
                with database(write=True) as conn:
                    result = catalog_store.save(conn, data, product, published, images)
                self.output({'product': result}, 201 if data.get('id') is None else 200)
            elif path == '/api/admin/storefront':
                self.output(update_storefront(data))
            elif path == '/api/admin/fulfillment':
                reference, state = data.get('id'), data.get('state')
                if not isinstance(reference, str) or not ORDER_ID.fullmatch(reference):
                    raise ShopError(400, 'Invalid order reference.')
                with database(write=True) as conn:
                    order = conn.execute('SELECT state, request, total FROM orders WHERE id = ?', (reference,)).fetchone()
                    if not order:
                        raise ShopError(404, 'Order not found.')
                    if FULFILLMENT.get(order['state']) != state or not state:
                        raise ShopError(409, 'This order cannot move to that status.')
                    conn.execute('UPDATE orders SET state = ? WHERE id = ?', (state, reference))
                    order_notifications.enqueue(conn, reference, json.loads(order['request']), order['total'], state, ORIGIN)
                self.output({'status': state})
            elif path == '/api/admin/inventory':
                sku, delta = data.get('sku'), data.get('delta')
                if not isinstance(sku, str) or type(delta) is not int or delta == 0 or abs(delta) > 10000:
                    raise ShopError(400, 'Invalid stock adjustment.')
                with database(write=True) as conn:
                    if sku not in catalog_store.prices(conn, published_only=False):
                        raise ShopError(400, 'Product stock is unavailable.')
                    result = conn.execute('UPDATE inventory SET available = available + ? WHERE sku = ? AND available + ? >= 0',
                                          (delta, sku, delta))
                    if result.rowcount != 1:
                        raise ShopError(409, 'Stock cannot go below zero.')
                self.output({'stock': stock()})
            else:
                raise ShopError(404, 'Unknown endpoint.')
        except (ShopError, catalog_store.CatalogError) as error:
            self.output({'error': str(error)}, error.status)
        except (ValueError, TypeError, KeyError):
            self.output({'error': 'Invalid request.'}, 400)
        except sqlite3.OperationalError:
            self.output({'error': 'Store temporarily busy. Try again.'}, 503)


if __name__ == '__main__':
    setup()
    if any(order_notifications.configured().values()):
        Thread(target=order_notifications.worker, args=(database,), daemon=True).start()
    port = int(os.environ.get('PORT', '3000'))
    ThreadingHTTPServer(('0.0.0.0', port), partial(Handler, directory=ROOT / 'public')).serve_forever()
