"""Server-rendered storefront, collection pages and product metadata."""
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from catalog_store import variants

PUBLIC = Path(__file__).resolve().parent / 'public'
CATALOG = json.loads((PUBLIC / 'catalog.json').read_text())
CONFIG = json.loads((PUBLIC / 'storefront.json').read_text())
TEMPLATE = (PUBLIC / 'index.html').read_text()

configured_url = os.environ.get('SHOP_PUBLIC_URL', '').rstrip('/')
_split = urlsplit(configured_url)
ORIGIN = configured_url if (_split.scheme == 'https' and _split.hostname
                            and not _split.username and not _split.query
                            and not _split.fragment and not _split.path) else ''

COLLECTIONS = {card['slug']: (section['id'], card)
               for section in CONFIG['sections'] for card in section['cards']}


INFORMATION = {
    '/terms-and-conditions': ('Terms & Conditions', 'Read the terms and conditions for using Todlrs.'),
    '/privacy-policy': ('Privacy Policy', 'Learn how Todlrs handles your personal information.'),
    '/return-and-refund-policy': ('Return & Refund Policy', 'See eligible returns, conditions and refund processing times.'),
    '/shipping-policy': ('Shipping Policy', 'Learn about shipping methods and delivery times across India.'),
    '/about': ('About Us', 'Meet Todlrs, a toy store powered by TRIVENI TRADERS.'),
    '/contact': ('Contact Us', 'Find Todlrs customer support, business details and the contact form.'),
}


def collection_items(slug, catalog):
    section, card = COLLECTIONS[slug]
    if section == 'departments':
        return [product for product in catalog if product['department'] == slug]
    if card.get('category'):
        return [product for product in catalog if product['category'] == card['category']]
    return [product for product in catalog if slug in product['collections']]


def asset(product):
    if product.get('photos'):
        return '/product-photos/' + product['photos'][0] + '.webp'
    return '/assets/toy-' + str(product['image']) + '.webp'


def robots():
    if not ORIGIN:
        return 'User-agent: *\nDisallow: /\n'
    return f'User-agent: *\nDisallow: /api/\nDisallow: /admin/\nSitemap: {ORIGIN}/sitemap.xml\n'


def sitemap(catalog):
    paths = ['/', *INFORMATION] + [f'/collections/{slug}' for slug in COLLECTIONS] + [f'/products/{product["id"]}' for product in catalog]
    urls = ''.join(f'<url><loc>{escape(ORIGIN + path)}</loc></url>' for path in paths)
    return '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + urls + '</urlset>'


def home_sections(config):
    december = datetime.now(ZoneInfo('Asia/Kolkata')).month == 12
    hero = config['hero']
    if december:
        hero = {**hero, 'kicker': 'CHRISTMAS AT TODLRS', 'title': 'Little gifts.',
                'accent': 'Big joy.', 'description': 'Find Christmas gifts for little builders, storytellers and the ones who love a cuddle.'}
    season = ' hero-christmas' if december else ''
    link = '/collections/toys' if december else '#departments'
    label = 'Shop Christmas gifts' if december else 'Explore departments'
    image = 'hero-christmas' if december else 'hero'
    alt = 'Children opening gifts and playing in a Christmas playroom' if december else 'Children building a tower with colourful toys'
    decoration = '<span class="christmas-seal" aria-hidden="true">✦</span>' if december else ''
    markup = [f'''
      <section class="hero{season}" aria-labelledby="hero-title">
        <div class="hero-copy">
          <span class="hero-sparkle" aria-hidden="true">✦</span>
          <p class="kicker">{escape(hero['kicker'])}</p>
          <h1 id="hero-title">{escape(hero['title'])}<br><em>{escape(hero['accent'])}</em></h1>
          <p class="hero-text">{escape(hero['description'])}</p>
          <a class="button primary hero-button" href="{link}">{label} <span class="arrow" aria-hidden="true"></span></a>
        </div>
        <div class="hero-picture"><img src="/assets/{image}.webp"
          srcset="/assets/{image}-small.webp 760w, /assets/{image}.webp 1500w"
          sizes="(max-width: 700px) 92vw, 52vw"
          alt="{alt}" fetchpriority="high" width="1500" height="1000">
          {decoration or '<span class="picture-flower" aria-hidden="true">✿</span>'}
        </div>
      </section>''']
    for section in config['sections']:
        section_id = escape(section['id'])
        cards = ''.join(
            f'<a href="/collections/{escape(card["slug"])}" class="collection {escape(card["color"])}">'
            f'<img src="{asset(card)}" alt="" width="528" height="504" loading="lazy">'
            f'<span>{escape(card["label"])} <b class="arrow" aria-hidden="true"></b></span></a>'
            for card in section['cards']
        )
        markup.append(f'''
          <section class="collections section" id="{section_id}" aria-labelledby="{section_id}-title">
            <div class="section-heading"><h2 id="{section_id}-title">{escape(section['title'])}</h2></div>
            <div class="collection-grid">{cards}</div>
          </section>''')
    return ''.join(markup)


def product_section(product):
    name = escape(product['name'])
    department = escape(product['department'])
    options = product.get('variants', [])
    select = ''
    if options:
        choices = ''.join(f'<option value="{escape(item["id"])}">{escape(item["size"])}</option>' for item in options)
        select = '<label>Size<select name="sku" required><option value="">Select a size</option>' + choices + '</select></label>'
    gallery = ''.join(
        f'<a href="/product-photos/{photo}.webp" aria-label="View additional photo {index}">'
        f'<img src="/product-photos/{photo}.webp" alt="{name}, photo {index}" loading="lazy" width="112" height="112"></a>'
        for index, photo in enumerate(product.get('photos', [])[1:], start=2)
    )
    return f'''
      <section class="section product-page">
        <a class="back-link" href="/collections/{department}">‹ {escape(COLLECTIONS[product['department']][1]['label'])}</a>
        <div class="product-page-grid">
          <div class="product-page-images">
            <img src="{asset(product)}" alt="{name}" width="528" height="504" fetchpriority="high" class="product-page-primary">
            {f'<div class="product-photo-links">{gallery}</div>' if gallery else ''}
          </div>
          <div>
            <p class="meta">{escape(product['category'])} {escape(product['age'])}</p>
            <h1>{name}</h1>
            <p class="price">₹{product['price']:,}</p>
            <p>{escape(product['description'])}</p>
            <form class="modal-form product-buy" data-product-form="{escape(product['id'])}">
              {select}
              <label>Quantity<input type="number" name="units" value="1" min="1" max="99" required></label>
              <p class="meta" data-form-stock></p>
              <button class="button primary" type="submit" disabled>Add to bag</button>
            </form>
          </div>
        </div>
      </section>'''


def seo_head(title, description, path, product, inventory):
    head = [f'<title>{escape(title)}</title>',
            f'<meta name="description" content="{escape(description)}">',
            f'<meta property="og:title" content="{escape(title)}">',
            f'<meta property="og:description" content="{escape(description)}">',
            f'<meta property="og:type" content="{"product" if product else "website"}">']
    if ORIGIN:
        url = ORIGIN + path
        image = ORIGIN + (asset(product) if product else '/assets/hero.webp')
        head.extend((f'<link rel="canonical" href="{escape(url)}">',
                     f'<meta property="og:url" content="{escape(url)}">',
                     f'<meta property="og:image" content="{escape(image)}">'))
        if product:
            offers = [
                {'@type': 'Offer', 'sku': item['id'], 'price': product['price'], 'priceCurrency': 'INR',
                 'availability': 'https://schema.org/' + ('InStock' if inventory.get(item['id']) else 'OutOfStock'),
                 'url': url}
                for item in variants(product)
            ]
            if len(offers) == 1:
                structured = {'@context': 'https://schema.org', '@type': 'Product',
                              'name': product['name'], 'description': description, 'image': image,
                              'brand': {'@type': 'Brand', 'name': 'Todlrs'}, 'offers': offers[0]}
            else:
                structured = {'@context': 'https://schema.org', '@type': 'ProductGroup',
                              'name': product['name'], 'description': description, 'image': image,
                              'productGroupID': product['id'], 'variesBy': 'https://schema.org/size',
                              'brand': {'@type': 'Brand', 'name': 'Todlrs'},
                              'hasVariant': [
                                  {'@type': 'Product', 'name': f'{product["name"]} · {item["size"]}',
                                   'sku': item['id'], 'size': item['size'], 'image': image, 'offers': offer}
                                  for item, offer in zip(variants(product), offers)
                              ]}
            safe = json.dumps(structured).replace('<', '\\u003c')
            head.append(f'<script type="application/ld+json">{safe}</script>')
    else:
        head.append('<meta name="robots" content="noindex, nofollow">')
    return '\n'.join(head)


def render(path, inventory=None, settings=None, catalog=CATALOG):
    config = CONFIG
    if settings:
        config = {**CONFIG, 'title': settings['title'], 'description': settings['description'],
                  'hero': {**CONFIG['hero'], **settings['hero']},
                  'sections': [{**section, 'title': settings['headings'][section['id']]}
                               for section_id in settings['section_order']
                               for section in CONFIG['sections'] if section['id'] == section_id]}
    title, description = config['title'], config['description']
    shop_title = 'Shop favourites'
    home, product_page, context, hidden = '', '', '', ''
    product = None
    products = catalog
    if path == '/':
        home = home_sections(config)
    elif path.startswith('/collections/'):
        slug = path.removeprefix('/collections/')
        if slug not in COLLECTIONS:
            return None
        _, card = COLLECTIONS[slug]
        shop_title, description = card['label'], card['description']
        title = shop_title + ' | Todlrs'
        products = collection_items(slug, catalog)
        ids = ' '.join(product['id'] for product in products)
        context = f'data-collection="{escape(slug)}" data-collection-products="{escape(ids)}"'
        home = f'<section class="section collection-intro"><h1>{escape(shop_title)}</h1><p>{escape(description)}</p></section>'
        shop_title = 'Browse ' + shop_title.lower()
    elif path in INFORMATION:
        heading, description = INFORMATION[path]
        title = heading + ' | Todlrs'
        body = (PUBLIC.parent / 'information' / (path[1:] + '.html')).read_text()
        product_page = f'<article class="section info-page" id="store-info"><h1>{escape(heading)}</h1>{body}</article>'
        products = []
        hidden = 'hidden'
    elif path.startswith('/products/'):
        product = next((item for item in catalog if item['id'] == path.removeprefix('/products/')), None)
        if not product:
            return None
        title, description = product['name'] + ' | Todlrs', product['description']
        product_page = product_section(product)
        products = []
        hidden = 'hidden'
    else:
        return None
    links = ''.join(
        f'<article class="product"><a href="/products/{escape(item["id"])}">'
        f'<img src="{asset(item)}" alt="" width="528" height="504" loading="lazy">'
        f'<h3>{escape(item["name"])}</h3><p class="price">₹{item["price"]:,}</p></a></article>'
        for item in products
    )
    replacements = {'STORE_HEAD': seo_head(title, description, path, product, inventory or {}),
                    'STORE_CONTEXT': context, 'HOME_SECTIONS': home, 'PRODUCT_PAGE': product_page,
                    'SHOP_VISIBILITY': hidden, 'SHOP_TITLE': escape(shop_title), 'CRAWLABLE_PRODUCTS': links}
    page = TEMPLATE
    for key, value in replacements.items():
        page = page.replace(f'<!-- {key} -->', value)
    return page
