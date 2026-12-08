const access = document.querySelector('#access');
const adjust = document.querySelector('#adjust');
const status = document.querySelector('#status');
const orders = document.querySelector('#orders');
const inventory = document.querySelector('#inventory');
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const names = {};
async function refreshAdminInventory() {
  const catalog = await request('/catalog.json');
  adjust.elements.sku.replaceChildren();
  for (const product of catalog) {
    for (const item of product.variants || [{ id: product.id }]) {
      const name = product.name + (item.size ? ' · ' + item.size : '');
      names[item.id] = name;
      adjust.elements.sku.add(new Option(name, item.id));
    }
  }
  const snapshot = await request('/api/inventory');
  displayInventory(snapshot.stock);
}
refreshAdminInventory().catch(() => { status.textContent = 'Catalog unavailable.'; });
document.addEventListener('catalog-saved', () => {
  refreshAdminInventory().catch(() => { status.textContent = 'Catalog unavailable.'; });
});

function displayInventory(stock) {
  inventory.replaceChildren(...Object.entries(names).filter(([sku]) => Object.hasOwn(stock, sku)).map(([sku, name]) => {
    const row = document.createElement('li');
    row.textContent = name + ' · ' + stock[sku];
    return row;
  }));
}

async function request(path, method = 'GET', body) {
  const response = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    cache: 'no-store',
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (response.status === 401) location.replace('/admin/login.html');
  if (!response.ok) throw new Error(result.error);
  return result;
}

access.addEventListener('submit', async event => {
  event.preventDefault();
  orders.replaceChildren();
  try {
    const result = await request('/api/admin/orders');
    for (const order of result.orders) {
      const card = document.createElement('article');
      const heading = document.createElement('strong');
      heading.textContent = order.id;
      const summary = document.createElement('p');
      summary.textContent = order.state.replaceAll('_', ' ') + ' · ' + money.format(order.total / 100);
      const delivery = document.createElement('p');
      const { name, phone, address, state, pin, email, items, lines: snapshots } = order.request;
      delivery.textContent = [name, phone, email, address, state, pin].filter(Boolean).join(' · ');
      const lines = document.createElement('p');
      lines.textContent = Object.entries(items).map(([sku, units]) => units + ' × ' + (snapshots?.[sku]?.name || names[sku] || sku)).join(' · ');
      card.append(heading, summary, delivery, lines);
      const next = { cod_received: 'packing', paid: 'packing', packing: 'dispatched', dispatched: 'delivered' }[order.state];
      if (next) {
        const advance = document.createElement('button');
        advance.type = 'button';
        advance.textContent = 'Mark ' + next;
        advance.addEventListener('click', async () => {
          advance.disabled = true;
          try {
            await request('/api/admin/fulfillment', 'POST', { id: order.id, state: next });
            access.requestSubmit();
          } catch (error) {
            status.textContent = error.message;
            advance.disabled = false;
          }
        });
        card.append(advance);
      }
      orders.append(card);
    }
    status.textContent = result.orders.length ? 'Orders loaded.' : 'No orders yet.';
  } catch (error) {
    status.textContent = error.message;
  }
});

adjust.addEventListener('submit', async event => {
  event.preventDefault();
  try {
    const data = await request('/api/admin/inventory', 'POST', {
      sku: adjust.elements.sku.value,
      delta: adjust.elements.delta.valueAsNumber,
    });
    displayInventory(data.stock);
    adjust.elements.delta.value = '';
    status.textContent = 'Inventory updated.';
  } catch (error) {
    status.textContent = error.message;
  }
});

fetch('/api/inventory').then(response => response.json()).then(data => displayInventory(data.stock))
  .catch(() => { status.textContent = 'Inventory unavailable.'; });
const stream = new EventSource('/api/inventory/events');
stream.onmessage = event => displayInventory(JSON.parse(event.data));

const editStorefront = document.querySelector('#load-storefront');
const storefrontForm = document.querySelector('#storefront-form');
editStorefront.addEventListener('click', async () => {
  try {
    const data = await request('/api/admin/storefront');
    for (const [key, value] of Object.entries(data.hero)) storefrontForm.elements['hero_' + key].value = value;
    for (const [key, value] of Object.entries(data.headings)) storefrontForm.elements[key].value = value;
    storefrontForm.elements.seo_title.value = data.title;
    storefrontForm.elements.seo_description.value = data.description;
    storefrontForm.elements.first.value = data.section_order[0];
    document.querySelector('#storefront-editor').hidden = false;
    storefrontForm.elements.seo_title.focus();
  } catch (error) {
    status.textContent = error.message;
  }
});

storefrontForm.addEventListener('submit', async event => {
  event.preventDefault();
  const fields = Object.fromEntries(new FormData(storefrontForm));
  try {
    await request('/api/admin/storefront', 'POST', {
      title: fields.seo_title, description: fields.seo_description,
      hero: {title: fields.hero_title, accent: fields.hero_accent, description: fields.hero_description},
      headings: {departments: fields.departments, collections: fields.collections},
      section_order: [fields.first, fields.first === 'departments' ? 'collections' : 'departments'],
    });
    status.textContent = 'Homepage and SEO settings saved.';
  } catch (error) {
    status.textContent = error.message;
  }
});

document.querySelector('#load-messages').addEventListener('click', async () => {
  const inbox = document.querySelector('#contact-inbox');
  const container = document.querySelector('#contact-messages');
  inbox.hidden = true;
  container.replaceChildren();
  try {
    const { messages } = await request('/api/admin/contact');
    for (const entry of messages) {
      const article = document.createElement('article');
      const sender = document.createElement('h3');
      sender.textContent = entry.name;
      const email = document.createElement('p');
      email.textContent = entry.email;
      const date = document.createElement('time');
      const created = new Date(entry.created * 1000);
      date.dateTime = created.toISOString();
      date.textContent = created.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' });
      const message = document.createElement('p');
      message.style.whiteSpace = 'pre-wrap';
      message.textContent = entry.message;
      article.append(sender, email, date, message);
      container.append(article);
    }
    inbox.hidden = false;
    if (!messages.length) container.textContent = 'No contact messages yet.';
    status.textContent = '';
  } catch (error) {
    status.textContent = error.message;
  }
});

document.querySelector('#sign-out').addEventListener('click', async () => {
  try {
    await request('/api/admin/logout', 'POST', {});
    location.replace('/admin/login.html');
  } catch (error) {
    status.textContent = error.message;
  }
});
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });

// The private preview can offer a source export to its signed-in owner.
fetch('/admin/todlrs-source.zip', { method: 'HEAD', cache: 'no-store' })
  .then(response => {
    if (!response.ok || response.redirected) return;
    const download = document.createElement('a');
    download.href = '/admin/todlrs-source.zip';
    download.download = 'todlrs-source.zip';
    download.textContent = 'Download Todlrs source for Render';
    document.querySelector('#access').after(download);
  })
  .catch(() => {});

document.querySelector('#load-feedback').addEventListener('click', async () => {
  const inbox = document.querySelector('#feedback-inbox');
  const entries = document.querySelector('#feedback-entries');
  const summary = document.querySelector('#notification-summary');
  try {
    const result = await request('/api/admin/feedback');
    entries.replaceChildren();
    for (const feedback of result.feedback) {
      const row = document.createElement('article');
      const rating = document.createElement('strong');
      rating.textContent = feedback.rating + ' out of 5';
      const reference = document.createElement('p');
      reference.textContent = 'Order ' + feedback.order_id;
      const comment = document.createElement('p');
      comment.textContent = feedback.comment;
      comment.style.whiteSpace = 'pre-wrap';
      row.append(rating, reference, comment);
      entries.append(row);
    }
    if (!result.feedback.length) entries.textContent = 'No feedback yet.';
    summary.replaceChildren();
    for (const [channel, enabled] of Object.entries(result.channels)) {
      const item = document.createElement('li');
      const counts = result.notifications.find(entry => entry.channel === channel);
      const accepted = counts?.accepted ?? 0;
      const failed = counts?.failed ?? 0;
      const pending = (counts?.total ?? 0) - accepted - failed;
      item.textContent = (channel === 'sms' ? 'SMS' : 'Email') + (enabled
        ? ' · ' + accepted + ' accepted, ' + pending + ' queued, ' + failed + ' failed'
        : ' · Provider not configured');
      summary.append(item);
    }
    inbox.hidden = false;
    status.textContent = '';
  } catch (error) {
    status.textContent = error.message;
  }
});
