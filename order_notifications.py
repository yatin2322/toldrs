"""Durable order notification outbox for authenticated SMTP and MSG91."""
import hashlib
import json
import logging
import os
import smtplib
import ssl
import time
from email.message import EmailMessage
from urllib.request import Request, urlopen

SMTP_HOST = os.getenv('SHOP_SMTP_HOST', '')
SMTP_USER = os.getenv('SHOP_SMTP_USER', '')
SMTP_PASSWORD = os.getenv('SHOP_SMTP_PASSWORD', '')
MAIL_FROM = os.getenv('SHOP_EMAIL_FROM', '')
MSG91_KEY = os.getenv('SHOP_MSG91_AUTH_KEY', '')
MSG91_TEMPLATE = os.getenv('SHOP_MSG91_TEMPLATE_ID', '')
STATUSES = {
    'confirmed': 'Order confirmed',
    'paid': 'Payment received and order confirmed',
    'packing': 'Order being packed',
    'dispatched': 'Order dispatched',
    'delivered': 'Order delivered',
    'cancelled': 'Order cancelled',
    'updated': 'Order updated',
}
RETRY_LIMIT = 5


def configured():
    return {'email': bool(SMTP_HOST and SMTP_USER and SMTP_PASSWORD and MAIL_FROM),
            'sms': bool(MSG91_KEY and MSG91_TEMPLATE)}


def setup(conn):
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS order_notifications (
            id INTEGER PRIMARY KEY, order_id TEXT NOT NULL, event TEXT NOT NULL,
            channel TEXT NOT NULL, recipient TEXT NOT NULL, payload TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, next_attempt INTEGER NOT NULL,
            accepted_at INTEGER,
            UNIQUE(order_id, event, channel)
        );
        CREATE INDEX IF NOT EXISTS order_notification_jobs
        ON order_notifications(accepted_at, next_attempt);
        CREATE TABLE IF NOT EXISTS order_feedback (
            order_id TEXT PRIMARY KEY, rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
            comment TEXT NOT NULL, created INTEGER NOT NULL
        );
    ''')


def enqueue(conn, reference, details, total, event, origin, key=None):
    payload = json.dumps({'title': STATUSES[event], 'event': event, 'total': total,
                          'url': origin + '/?order=' + reference if origin else ''})
    for channel, enabled in configured().items():
        recipient = details.get('email' if channel == 'email' else 'phone')
        if enabled and recipient:
            conn.execute('''INSERT OR IGNORE INTO order_notifications
                (order_id, event, channel, recipient, payload, next_attempt) VALUES (?, ?, ?, ?, ?, ?)''',
                (reference, key or event, channel, recipient, payload, int(time.time())))


def send_email(job, payload):
    message = EmailMessage()
    message['Subject'] = 'Todlrs · ' + payload['title']
    message['From'] = MAIL_FROM
    message['To'] = job['recipient']
    message['Reply-To'] = 'support@todlrs.in'
    message_id = hashlib.sha256((job['order_id'] + ':' + job['event']).encode()).hexdigest()
    message['Message-ID'] = f'<{message_id}@todlrs.in>'
    total = f"₹{payload['total'] / 100:,.2f}"
    body = [payload['title'] + '.', 'Reference: ' + job['order_id']]
    if payload['event'] != 'cancelled':
        body.append('Order total: ' + total)
    if payload['url']:
        label = 'Track your order and leave feedback' if payload['event'] == 'delivered' else 'Track your order'
        body.append(label + ': ' + payload['url'])
    body.append('Need help? Email support@todlrs.in or call +91 90363 17803.')
    message.set_content('\n\n'.join(body))
    context = ssl.create_default_context()
    port = int(os.getenv('SHOP_SMTP_PORT', '587'))
    if port == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, port, timeout=12, context=context) as client:
            client.login(SMTP_USER, SMTP_PASSWORD)
            client.send_message(message)
    else:
        with smtplib.SMTP(SMTP_HOST, port, timeout=12) as client:
            client.starttls(context=context)
            client.login(SMTP_USER, SMTP_PASSWORD)
            client.send_message(message)


def send_sms(job, payload):
    body = {'template_id': MSG91_TEMPLATE, 'short_url': '0', 'recipients': [{
        'mobiles': job['recipient'].removeprefix('+'),
        'reference': job['order_id'][-8:].upper(),
        'status': 'Payment confirmed' if payload['event'] == 'paid' else payload['title'],
    }]}
    request = Request('https://control.msg91.com/api/v5/flow/', json.dumps(body).encode(),
                      {'authkey': MSG91_KEY, 'Content-Type': 'application/json'})
    with urlopen(request, timeout=12) as response:
        if json.load(response).get('type') != 'success':
            raise RuntimeError('SMS provider did not accept the message.')


def process_one(database):
    channels = [channel for channel, enabled in configured().items() if enabled]
    if not channels:
        return False
    now = int(time.time())
    placeholders = ','.join('?' for _ in channels)
    with database(write=True) as conn:
        job = conn.execute(f'''SELECT * FROM order_notifications WHERE accepted_at IS NULL
            AND next_attempt <= ? AND attempts < ? AND channel IN ({placeholders})
            ORDER BY next_attempt, id LIMIT 1''', (now, RETRY_LIMIT, *channels)).fetchone()
        if job is None:
            return False
        conn.execute('UPDATE order_notifications SET next_attempt = ? WHERE id = ?', (now + 120, job['id']))

    try:
        payload = json.loads(job['payload'])
        (send_email if job['channel'] == 'email' else send_sms)(job, payload)
    except Exception:
        attempts = job['attempts'] + 1
        with database(write=True) as conn:
            conn.execute('UPDATE order_notifications SET attempts = ?, next_attempt = ? WHERE id = ?',
                         (attempts, int(time.time()) + 30 * 2 ** attempts, job['id']))
        logging.warning('Order notification %s failed (attempt %s, %s)', job['id'], attempts, job['channel'])
    else:
        with database(write=True) as conn:
            conn.execute('UPDATE order_notifications SET accepted_at = ? WHERE id = ?', (int(time.time()), job['id']))
    return True


def worker(database):
    while True:
        try:
            if process_one(database):
                continue
        except Exception as error:
            logging.warning('Order notification worker paused after %s', type(error).__name__)
        time.sleep(5)
