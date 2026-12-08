"""Persistent catalog records and image storage for the owner editor."""
import base64
import binascii
import io
import json
import re
from uuid import uuid4

from PIL import Image, ImageOps

DEPARTMENTS = {
    'toys': 'Toys',
    'baby': 'Baby clothing & accessories',
    'kids': 'Kids clothing',
    'maternity': 'Maternity',
    'care': 'Baby care',
}
TOY_COLLECTIONS = {'preschool': 'Preschool toys', 'kindergarten': 'Kindergarten toys'}
MAX_PHOTOS = 4
MAX_IMAGE_BYTES = 2 * 1024 * 1024


class CatalogError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def variants(product):
    return product.get('variants') or [{'id': product['id']}]


def setup_catalog(conn, samples):
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS catalog_products (
            id TEXT PRIMARY KEY, document TEXT NOT NULL,
            published INTEGER NOT NULL CHECK (published IN (0,1)), revision INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS catalog_photos (
            id TEXT PRIMARY KEY, product_id TEXT NOT NULL, image BLOB NOT NULL
        );
    ''')
    for product in samples:
        conn.execute('INSERT OR IGNORE INTO catalog_products VALUES (?, ?, 1, 1)',
                     (product['id'], json.dumps(product)))
        for item in variants(product):
            conn.execute('INSERT OR IGNORE INTO inventory VALUES (?, 20)', (item['id'],))


def documents(conn, published_only=True):
    where = ' WHERE published = 1' if published_only else ''
    rows = conn.execute('SELECT document, published, revision FROM catalog_products' + where + ' ORDER BY rowid')
    return [json.loads(row['document']) if published_only else
            {**json.loads(row['document']), 'published': bool(row['published']), 'revision': row['revision']}
            for row in rows]


def prices(conn, published_only=True):
    return {
        item['id']: (product['name'] + (' · ' + item['size'] if 'size' in item else ''), product['price'] * 100)
        for product in documents(conn, published_only) for item in variants(product)
    }


def public_photo(conn, image_id, owner):
    row = conn.execute(
        '''SELECT image, published FROM catalog_photos JOIN catalog_products ON catalog_products.id = product_id
           WHERE catalog_photos.id = ?''', (image_id,)
    ).fetchone()
    return row['image'] if row and (row['published'] or owner) else None


def clean_image(value):
    if not isinstance(value, str):
        raise CatalogError('Select a JPEG, PNG, or WebP photo.')
    prefix, separator, encoded = value.partition(',')
    if not separator or prefix not in ('data:image/jpeg;base64', 'data:image/png;base64', 'data:image/webp;base64'):
        raise CatalogError('Select a JPEG, PNG, or WebP photo.')
    if len(encoded) > (MAX_IMAGE_BYTES + 2) // 3 * 4:
        raise CatalogError('Each photo must be 2 MB or smaller.')
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_IMAGE_BYTES:
            raise CatalogError('Each photo must be 2 MB or smaller.')
        with Image.open(io.BytesIO(raw), formats=('JPEG', 'PNG', 'WEBP')) as image:
            if image.width * image.height > 24_000_000 or getattr(image, 'is_animated', False):
                raise CatalogError('Use a still photo of up to 24 megapixels.')
            photo = ImageOps.exif_transpose(image)
            photo.thumbnail((1400, 1400))
            photo = photo.convert('RGBA' if 'A' in photo.getbands() else 'RGB')
            output = io.BytesIO()
            photo.save(output, 'WEBP', quality=86)
            return output.getvalue()
    except (OSError, ValueError, binascii.Error, Image.DecompressionBombError) as error:
        raise CatalogError('One of the photos could not be read.') from error


def text(data, key, max_length, required=True):
    value = data.get(key, '')
    if not isinstance(value, str) or len(value.strip()) > max_length or (required and not value.strip()):
        raise CatalogError(f'Check the {key} field.')
    return value.strip()


def integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise CatalogError(f'{label} must be a whole number from {minimum} to {maximum}.')
    return value


def prepare(data):
    name = text(data, 'name', 100)
    department = text(data, 'department', 20)
    if department not in DEPARTMENTS:
        raise CatalogError('Choose a department.')
    collections = data.get('collections', [])
    if (not isinstance(collections, list) or len(collections) > len(TOY_COLLECTIONS)
            or any(not isinstance(item, str) or item not in TOY_COLLECTIONS for item in collections)
            or (collections and department != 'toys')):
        raise CatalogError('Choose valid toy collections.')
    price = integer(data.get('price'), 1, 1_000_000, 'Selling price in rupees')
    compare = integer(data.get('compare', 0), 0, 1_000_000, 'MRP in rupees')
    if compare and compare < price:
        raise CatalogError('MRP must be at least the selling price.')
    badge = data.get('badge', '')
    if badge not in ('', 'New', 'Bestseller'):
        raise CatalogError('Choose a valid product label.')
    published = data.get('published')
    if type(published) is not bool:
        raise CatalogError('Choose Draft or Published.')
    photos = data.get('photos', [])
    if not isinstance(photos, list) or len(photos) > MAX_PHOTOS:
        raise CatalogError('Add up to four product photos.')
    images = []
    for photo in photos:
        if isinstance(photo, dict) and 'upload' in photo:
            images.append((uuid4().hex, clean_image(photo['upload'])))
        elif isinstance(photo, dict) and isinstance(photo.get('id'), str):
            images.append((photo['id'], None))
        else:
            raise CatalogError('Invalid product photo.')
    if len({image_id for image_id, _ in images}) != len(images):
        raise CatalogError('Use each photo once.')
    product = {'name': name, 'department': department, 'category': text(data, 'category', 55),
               'age': text(data, 'age', 35, False), 'description': text(data, 'description', 3000),
               'price': price, 'compare': compare, 'collections': list(dict.fromkeys(collections)),
               'badge': badge}
    return product, published, images


def set_available(conn, sku, new_stock, expected):
    quantity = integer(new_stock, 0, 100000, 'Available stock')
    row = conn.execute('SELECT available FROM inventory WHERE sku = ?', (sku,)).fetchone()
    if not row:
        conn.execute('INSERT INTO inventory VALUES (?, ?)', (sku, quantity))
    elif quantity != expected:
        if type(expected) is not int or row['available'] != expected:
            raise CatalogError('Stock changed while you were editing. Reload the product and try again.', 409)
        conn.execute('UPDATE inventory SET available = ? WHERE sku = ?', (quantity, sku))


def save(conn, data, product, published, images):
    requested = data.get('id')
    existing = None
    if requested is not None:
        if not isinstance(requested, str):
            raise CatalogError('Invalid product reference.')
        existing = conn.execute('SELECT document, revision FROM catalog_products WHERE id = ?', (requested,)).fetchone()
        if not existing:
            raise CatalogError('Product not found.', 404)
        if type(data.get('revision')) is not int or data['revision'] != existing['revision']:
            raise CatalogError('This product was edited elsewhere. Reload it and try again.', 409)
    old = json.loads(existing['document']) if existing else {}
    slug = re.sub(r'[^a-z0-9]+', '-', product['name'].lower()).strip('-')[:50].rstrip('-')
    product_id = requested if existing else f'{slug or "product"}-{uuid4().hex[:12]}'
    product.update(id=product_id, color=old.get('color', 'lilac'))

    old_sizes = {item['id'] for item in old.get('variants', [])}
    sizes = data.get('sizes', [])
    if not isinstance(sizes, list) or len(sizes) > 30:
        raise CatalogError('Add up to 30 sizes or variants.')
    seen_ids, seen_sizes = set(), set()
    new_variants = []
    for size in sizes:
        if not isinstance(size, dict):
            raise CatalogError('Invalid variant.')
        label = text(size, 'size', 50)
        sku = size.get('id') or f'{product_id}-{uuid4().hex[:12]}'
        if not isinstance(sku, str) or (size.get('id') and sku not in old_sizes) or sku in seen_ids or label.casefold() in seen_sizes:
            raise CatalogError('Each variant must have a unique name and SKU.')
        seen_ids.add(sku)
        seen_sizes.add(label.casefold())
        set_available(conn, sku, size.get('stock'), size.get('expected_stock'))
        new_variants.append({'id': sku, 'size': label})
    if new_variants:
        product['variants'] = new_variants
    else:
        set_available(conn, product_id, data.get('stock'), data.get('expected_stock'))

    original_photos = set(old.get('photos', []))
    sample_image = old.get('image') if data.get('keep_sample') is True else None
    for image_id, content in images:
        if content is None and image_id not in original_photos:
            raise CatalogError('One photo no longer belongs to this product.')
        if content is not None:
            conn.execute('INSERT INTO catalog_photos VALUES (?, ?, ?)', (image_id, product_id, content))
    product['photos'] = [image_id for image_id, _ in images]
    if sample_image and not images:
        product['image'] = sample_image
    if published and not (product['photos'] or product.get('image')):
        raise CatalogError('Add a photo before publishing the product.')

    revision = existing['revision'] + 1 if existing else 1
    values = (json.dumps(product), int(published), revision, product_id)
    if existing:
        conn.execute('UPDATE catalog_products SET document = ?, published = ?, revision = ? WHERE id = ?', values)
    else:
        conn.execute('INSERT INTO catalog_products(document, published, revision, id) VALUES (?, ?, ?, ?)', values)
    for removed in original_photos - set(product['photos']):
        conn.execute('DELETE FROM catalog_photos WHERE id = ? AND product_id = ?', (removed, product_id))
    return {**product, 'published': published, 'revision': revision}
