const get = id => document.getElementById(id);
const productsRoot = get('products');
const dialog = get('dialog');
const content = get('dialog-content');
const money = value => '₹' + value.toLocaleString('en-IN', { maximumFractionDigits: 2 });
const heart = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.8 9c0 4-8.8 9.5-8.8 9.5S3.2 13 3.2 9a4.5 4.5 0 0 1 8.8-1 4.5 4.5 0 0 1 8.8 1Z"/></svg>';
const statuses = {
  cod_received: 'Order received · Cash on delivery',
  payment_creating: 'Preparing payment',
  payment_pending: 'Awaiting payment',
  paid: 'Paid',
  payment_failed: 'Payment could not be started',
  payment_expired: 'Payment link expired',
  payment_cancelled: 'Payment cancelled',
  packing: 'Being packed',
  dispatched: 'Dispatched',
  delivered: 'Delivered',
  cancelled: 'Cancelled',
};
const escapeHTML = value => String(value).replace(/[&<>"']/g, char =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);

function stored(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

function remember(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch {}
}

const savedCart = stored('todlrs-cart', {});
let cart = savedCart && typeof savedCart === 'object' && !Array.isArray(savedCart) ? savedCart : {};
const savedFavorites = stored('todlrs-favorites', []);
const favorites = new Set(Array.isArray(savedFavorites) ? savedFavorites : []);
let coupon = stored('todlrs-coupon', '') === 'PLAY10' ? 'PLAY10' : '';
let catalog = [];
let skuCatalog = [];
let shippingRules;
let assortment = [];
const collectionSlug = document.body.dataset.collection;
let stock = {};
let paymentMode = null;
let category = 'All';
let newOnly = false;
let activeView = '';
let checkoutKey;
let checkoutBody;
let pendingOrder = false;
let toastTimer;

async function request(path, body) {
  const response = await fetch(path, body === undefined ? { cache: 'no-store' } : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Something went wrong. Try again.');
  return result;
}

async function subscribeNewsletter(email) {
  const result = await request('/api/newsletter', { email });
  coupon = result.coupon;
  remember('todlrs-coupon', coupon);
  return 'Your code is ' + coupon + '. It has been added to your bag.';
}

function toast(message) {
  const area = get('toast');
  area.textContent = message;
  area.classList.add('visible');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => area.classList.remove('visible'), 2800);
}

function available(id) {
  return Math.min(stock[id] ?? 0, 99);
}

function lines() {
  return skuCatalog.filter(product => cart[product.id] > 0);
}

function updateCount() {
  get('bag-count').textContent = lines().reduce((count, product) => count + cart[product.id], 0);
}

function updateCart(id, units) {
  if (units > (cart[id] || 0) && units > available(id)) {
    toast('There aren’t enough units in stock.');
    return false;
  }
  if (units > 0) cart[id] = units;
  else delete cart[id];
  remember('todlrs-cart', cart);
  updateCount();
  return true;
}

function add(id, count = 1) {
  if (updateCart(id, (cart[id] || 0) + count)) toast('Added to your bag.');
}

function image(product) {
  return product.photos?.length
    ? '/product-photos/' + product.photos[0] + '.webp'
    : '/assets/toy-' + product.image + '.webp';
}

function price(product) {
  return '<span class="price">' + money(product.price) +
    (product.compare ? '<s>' + money(product.compare) + '</s>' : '') + '</span>';
}

function sizeField(product, label = 'Size') {
  if (!product.variants) return '';
  const options = product.variants.map(item =>
    `<option value="${item.id}" ${available(item.id) ? '' : 'disabled'}>${escapeHTML(item.size)}${available(item.id) ? '' : ' · Sold out'}</option>`).join('');
  return `<label><span class="sr-only">${escapeHTML(label)}</span><select name="sku" required><option value="">Select size</option>${options}</select></label>`;
}

function allSoldOut(product) {
  return product.variants ? product.variants.every(item => !available(item.id)) : !available(product.id);
}

function card(product) {
  const { id, color, badge } = product;
  const name = escapeHTML(product.name);
  const age = escapeHTML(product.age);
  const group = escapeHTML(product.category);
  return `<article class="product">
    <button class="product-image ${color}" type="button" data-details="${id}" aria-label="View ${name}"><img src="${image(product)}" alt="${name}" loading="lazy"></button>
    ${badge ? `<span class="badge">${badge}</span>` : ''}
    <button type="button" class="favorite icon-button" aria-label="Save ${name}" aria-pressed="${favorites.has(id)}" data-favorite="${id}">${heart}</button>
    <div class="product-info">
      <h3><a href="/products/${id}">${name}</a></h3>
      <p class="meta">${group}${age ? ' · ' + age : ''}</p>
      <div class="product-bottom">${price(product)}
        ${product.variants
          ? `<form class="quick-size" data-product-form="${id}">${sizeField(product, 'Size for ' + product.name)}
              <button class="quick-add" type="submit" aria-label="Add ${name} to bag" ${allSoldOut(product) ? 'disabled' : ''}>${allSoldOut(product) ? 'Sold out' : '+ Add'}</button></form>`
          : `<button class="quick-add" type="button" data-add="${id}" ${available(id) ? '' : 'disabled'}>${available(id) ? '+ Add' : 'Sold out'}</button>`}
      </div>
    </div>
  </article>`;
}

function renderProducts() {
  const query = get('query').value.trim().toLowerCase();
  const age = get('age').value;
  const sort = get('sort').value;
  const results = assortment.filter(product =>
    (category === 'All' || product.category === category) &&
    (!newOnly || product.badge === 'New') &&
    (!age || product.age === age) &&
    [product.name, product.category, product.description, ...product.collections, ...(product.variants || []).map(item => item.size)].join(' ').toLowerCase().includes(query));
  if (sort === 'new') results.sort((a, b) => Number(b.badge === 'New') - Number(a.badge === 'New'));
  if (sort === 'low') results.sort((a, b) => a.price - b.price);
  if (sort === 'high') results.sort((a, b) => b.price - a.price);
  get('results').textContent = results.length ? results.length + (results.length === 1 ? ' product' : ' products') : 'No products match your filters.';
  productsRoot.innerHTML = results.map(card).join('');
  for (const tab of get('categories').children) {
    tab.setAttribute('aria-pressed', String('new' in tab.dataset ? newOnly : !newOnly && tab.dataset.category === category));
  }
}

function setCategory(value, showNew = false, reset = false) {
  category = value;
  newOnly = showNew;
  if (reset) {
    get('query').value = '';
    get('age').value = '';
    get('sort').value = 'featured';
  }
  renderProducts();
}

function show(view, body, wide = false) {
  activeView = view;
  dialog.classList.toggle('wide', wide);
  content.innerHTML = body;
  if (!dialog.open) dialog.showModal();
}

function details(id) {
  const product = catalog.find(item => item.id === id);
  if (!product) return;
  show('product', `<div class="modal-grid"><img src="${image(product)}" alt="${escapeHTML(product.name)}">
    <div><p class="meta">${escapeHTML(product.category)}${product.age ? ' · ' + escapeHTML(product.age) : ''}</p><h2 id="dialog-title">${escapeHTML(product.name)}</h2>
      <p>${price(product)}</p><p>${escapeHTML(product.description)}</p>
      <form class="modal-form" data-product-form="${id}">
        ${sizeField(product)}
        <label>Quantity<input type="number" name="units" value="1" min="1" max="99" required></label>
        <p class="meta" data-form-stock></p>
        <button class="button primary" type="submit">Add to bag</button>
      </form>
      <a class="back-link" href="/products/${id}">View product page ↗</a>
    </div></div>`, true);
  refreshProductForm(content.querySelector('[data-product-form]'));
}

function amounts(state = '') {
  const subtotal = lines().reduce((total, product) => total + product.price * cart[product.id], 0);
  const delivery = subtotal >= shippingRules.free_from ? 0 : state
    ? (state === shippingRules.origin ? shippingRules.within_state : shippingRules.interstate)
    : null;
  const discount = coupon ? subtotal / 10 : 0;
  return { subtotal, delivery, discount, total: subtotal + (delivery ?? 0) - discount };
}

function totals(state = '') {
  const {subtotal, delivery, discount, total} = amounts(state);
  return `<div class="totals" aria-live="polite">
    <div><span>Subtotal</span><span>${money(subtotal)}</span></div>
    <div><span>Delivery</span><span>${delivery === null ? 'Calculated at checkout' : delivery ? money(delivery) : 'Free'}</span></div>
    ${discount ? `<div><span>Welcome discount</span><span>−${money(discount)}</span></div>` : ''}
    <div><span>${delivery === null ? 'Before delivery' : 'Total'}</span><span>${money(total)}</span></div></div>`;
}

function hasStock() {
  return lines().length > 0 && lines().every(product => cart[product.id] <= available(product.id));
}

function cartView() {
  if (!lines().length) {
    show('cart', '<h2 id="dialog-title">Your bag</h2><p>Your bag is empty.</p><button type="button" class="button primary message" data-continue>Explore products</button>');
    return;
  }
  if (!shippingRules) return;
  const rows = lines().map(product => {
    const { id } = product;
    const name = escapeHTML(product.name);
    return `<div class="bag-row"><img src="${image(product)}" alt="">
      <div><strong>${name}</strong><div class="stepper">
        <button type="button" data-step="${id}" data-delta="-1" aria-label="Decrease ${name}">−</button>
        <span>${cart[id]}</span>
        <button type="button" data-step="${id}" data-delta="1" aria-label="Increase ${name}" ${cart[id] >= available(id) ? 'disabled' : ''}>+</button>
      </div><button type="button" class="text-button" data-remove="${id}">Remove</button></div>
      <strong>${money(product.price * cart[id])}</strong></div>`;
  }).join('');
  show('cart', `<h2 id="dialog-title">Your bag</h2>${rows}
    <form class="coupon" data-coupon><label class="sr-only" for="coupon">Discount code</label>
      <input id="coupon" name="coupon" placeholder="Discount code" value="${coupon}"><button class="button">Apply</button>
      ${coupon ? '<button class="text-button" type="button" data-clear-coupon>Remove</button>' : ''}
    </form>
    <p class="message" role="status" data-form-status></p>${totals()}
    <p class="message" data-stock-warning ${hasStock() ? 'hidden' : ''}>Stock has changed. Reduce unavailable quantities.</p>
    <button type="button" class="button primary message" data-checkout ${hasStock() ? '' : 'disabled'}>Continue to checkout</button>`);
}

function checkout() {
  if (!hasStock() || !shippingRules) return;
  show('checkout', `<h2 id="dialog-title">Checkout</h2>
    ${paymentMode === 'live' ? '' : '<p>Preview checkout. Use fictional delivery details.</p>'}
    ${totals()}<form class="modal-form" data-order>
      <label>Full name<input name="name" autocomplete="name" minlength="2" maxlength="100" required></label>
      <label>Email for order updates<input name="email" type="email" autocomplete="email" maxlength="254" required></label>
      <label>Delivery address<textarea name="address" autocomplete="street-address" minlength="8" maxlength="500" required></textarea></label>
      <div class="form-row"><label>Mobile number (+91)<input name="phone" autocomplete="tel-national" inputmode="numeric" pattern="[6-9][0-9]{9}" required></label>
      <label>PIN code<input name="pin" autocomplete="postal-code" inputmode="numeric" pattern="[1-9][0-9]{5}" required></label></div>
      <label>Delivery state or union territory<select name="state" autocomplete="address-level1" required>
        <option value="">Select your state</option>
        ${shippingRules.states.map(state => `<option>${escapeHTML(state)}</option>`).join('')}
      </select></label>
      <label>Payment<select name="payment_method">
        <option value="cod">Cash on delivery</option>
        ${paymentMode ? `<option value="razorpay">Pay online with Razorpay${paymentMode === 'test' ? ' (test mode)' : ''}</option>` : ''}
      </select></label>
      <p class="message" role="status" data-form-status></p>
      <p class="message" data-stock-warning hidden>Stock has changed. Return to your bag to update quantities.</p>
      <button class="button primary" type="submit">${paymentMode === 'live' ? 'Place order' : 'Place preview order'}</button>
      <button class="button" type="button" data-open="cart">Back to bag</button>
    </form>`);
}

function favoritesView() {
  const items = catalog.filter(product => favorites.has(product.id));
  show('favorites', `<h2 id="dialog-title">Your wishlist</h2>${items.length ?
    `<div class="products">${items.map(card).join('')}</div>` : '<p>Save a product using its heart button to find it here later.</p>'}`, true);
}

function discountView() {
  show('discount', `<h2 id="dialog-title">A little treat</h2><p>Subscribe for new arrivals and get 10% off your preview order.</p>
    <form class="modal-form" data-newsletter>
      <label>Email address<input name="email" type="email" autocomplete="email" maxlength="254" required></label>
      <button class="button primary">Get my code</button><p class="message" data-form-status role="status"></p>
    </form>`);
}

let managedOrder = null;

function trackingView(reference = stored('todlrs-last-order', '')) {
  managedOrder = null;
  show('tracking', `<h2 id="dialog-title">Track your order</h2>
    <form class="modal-form" data-track><label>Order reference<input name="reference" required maxlength="36" value="${escapeHTML(reference)}"></label>
    <button class="button primary">Check status</button><p class="message" data-form-status role="status"></p>
    <a data-resume-payment class="button" hidden>Continue to Razorpay</a></form>
    <section data-order-management hidden></section>`);
}

function managementOptions(result, endpoint) {
  const panel = content.querySelector('[data-order-management]');
  panel.hidden = false;
  if (!result.can_manage) {
    panel.innerHTML = '<p class="message">For changes to an online payment or an order already being processed, contact support.</p><div class="order-actions"><a class="button" href="https://wa.me/919036317803" target="_blank" rel="noopener noreferrer">WhatsApp support</a><a class="button" href="tel:+919036317803">Call support</a></div>';
    return;
  }
  managedOrder = { endpoint: endpoint + '/manage' };
  panel.innerHTML = `<form class="modal-form" data-manage-verify>
    <label>Order mobile number (+91)<input name="phone" type="tel" autocomplete="tel-national" inputmode="numeric" pattern="[0-9]{10}" required></label>
    <button type="submit" class="button">Edit or cancel order</button>
    <p class="message" data-form-status role="status"></p>
  </form>`;
}

function feedbackView(endpoint) {
  const panel = content.querySelector('[data-order-management]');
  panel.hidden = false;
  panel.innerHTML = `<form class="modal-form" data-feedback>
    <h3>How was your order?</h3>
    <label>Order mobile number (+91)<input name="phone" type="tel" autocomplete="tel-national" inputmode="numeric" pattern="[0-9]{10}" required></label>
    <label>Rating<select name="rating" required><option value="">Select a rating</option>
      <option value="5">5 · Excellent</option><option value="4">4 · Good</option>
      <option value="3">3 · Okay</option><option value="2">2 · Disappointing</option><option value="1">1 · Poor</option>
    </select></label>
    <label>Comments (optional)<textarea name="comment" maxlength="1500" rows="3"></textarea></label>
    <button class="button primary" type="submit">Send feedback</button>
    <p class="message" data-form-status role="status"></p>
  </form>`;
  panel.querySelector('form').dataset.feedback = endpoint + '/feedback';
}

function editOrderView(order, shipping) {
  const panel = content.querySelector('[data-order-management]');
  panel.innerHTML = `<form class="modal-form" data-manage-edit>
    <h3>Edit order</h3>
    <p>Current total ${money(order.total / 100)}. Changes to quantities or delivery may change your total.</p>
    ${order.items.length ? `<fieldset><legend>Order quantities</legend>${order.items.map(item =>
      `<label>${escapeHTML(item.name)}<input type="number" name="item:${escapeHTML(item.id)}" value="${item.units}" min="0" max="99" required></label>`).join('')}</fieldset>` : ''}
    <label>New delivery address (optional)<textarea name="address" maxlength="500" autocomplete="street-address"></textarea></label>
    <label>New PIN code<input name="pin" inputmode="numeric" pattern="[1-9][0-9]{5}" autocomplete="postal-code"></label>
    <label>Delivery state or union territory<select name="state" autocomplete="address-level1">
      <option value="">Keep existing state</option>${shipping.states.map(state =>
        `<option ${state === order.state ? 'selected' : ''}>${escapeHTML(state)}</option>`).join('')}
    </select></label>
    <p class="message" data-form-status role="status"></p>
    <div class="order-actions"><button class="button primary" type="submit" value="edit">Save changes</button>
    <button class="button" type="submit" value="cancel" formnovalidate>Cancel order</button></div>
  </form>`;
}

const views = { cart: cartView, favorites: favoritesView, discount: discountView, tracking: trackingView };

document.addEventListener('click', event => {
  const trigger = event.target.closest('button, a');
  if (!trigger) return;
  const data = trigger.dataset;
  if (data.open && !pendingOrder) views[data.open]?.();
  if (data.category) setCategory(data.category);
  if (data.homeFilter && !collectionSlug && !get('shop').hidden) {
    event.preventDefault();
    setCategory(data.homeFilter, false, true);
    get('shop').scrollIntoView();
  }
  if ('new' in data) setCategory('All', !newOnly, false);
  if (data.details) details(data.details);
  if (data.add) add(data.add);
  if (data.favorite) {
    if (favorites.has(data.favorite)) favorites.delete(data.favorite);
    else favorites.add(data.favorite);
    remember('todlrs-favorites', [...favorites]);
    for (const button of document.querySelectorAll(`[data-favorite="${data.favorite}"]`)) {
      button.setAttribute('aria-pressed', String(favorites.has(data.favorite)));
    }
    if (activeView === 'favorites') favoritesView();
  }
  if (data.step && updateCart(data.step, (cart[data.step] || 0) + Number(data.delta))) {
    cartView();
    content.querySelector(`[data-step="${data.step}"][data-delta="${data.delta}"]`)?.focus();
  }
  if (data.remove) {
    updateCart(data.remove, 0);
    cartView();
  }
  if ('checkout' in data) checkout();
  if ('clearCoupon' in data) {
    coupon = '';
    remember('todlrs-coupon', coupon);
    cartView();
  }
  if ('continue' in data) {
    dialog.close();
    get('shop').scrollIntoView();
  }
});

dialog.addEventListener('close', () => { activeView = ''; });
dialog.addEventListener('cancel', event => { if (pendingOrder) event.preventDefault(); });
get('find').addEventListener('click', () => {
  if (get('shop').hidden) location.assign('/#shop');
  else get('query').focus();
});
get('query').addEventListener('input', renderProducts);
get('age').addEventListener('change', renderProducts);
get('sort').addEventListener('change', renderProducts);

function refreshProductForm(form) {
  const product = catalog.find(item => item.id === form.dataset.productForm);
  if (!product) return;
  const select = form.elements.sku;
  if (select) {
    for (const item of product.variants) {
      const option = Array.from(select.options).find(option => option.value === item.id);
      if (!option) continue;
      option.disabled = !available(item.id);
      option.textContent = item.size + (available(item.id) ? '' : ' · Sold out');
    }
  }
  const sku = select ? select.value : product.id;
  const count = available(sku);
  const status = form.querySelector('[data-form-stock]');
  const button = form.querySelector('button[type="submit"]');
  button.disabled = sku ? !count : allSoldOut(product);
  if (form.classList.contains('quick-size')) button.textContent = allSoldOut(product) ? 'Sold out' : '+ Add';
  if (status) status.textContent = sku ? (count ? count + ' in stock' : 'Sold out') : 'Choose a size to check availability.';
  if (form.elements.units) form.elements.units.max = count || 1;
}

document.addEventListener('change', event => {
  if (event.target.name === 'state' && event.target.form?.hasAttribute('data-order')) {
    content.querySelector('.totals').outerHTML = totals(event.target.value);
  }
  if (event.target.name === 'payment_method' && event.target.form?.hasAttribute('data-order')) {
    event.target.form.querySelector('[type="submit"]').textContent = event.target.value === 'razorpay'
      ? 'Continue to Razorpay' : paymentMode === 'live' ? 'Place order' : 'Place preview order';
  }
  const form = event.target.closest('[data-product-form]');
  if (form && event.target.name === 'sku') refreshProductForm(form);
});

document.addEventListener('submit', event => {
  const form = event.target;
  if (!form.dataset.productForm) return;
  event.preventDefault();
  const id = form.elements.sku ? form.elements.sku.value : form.dataset.productForm;
  if (!id) return;
  add(id, form.elements.units ? Number(form.elements.units.value) : 1);
});

dialog.addEventListener('submit', async event => {
  const form = event.target;
  if (form.dataset.productForm) return;
  if (form.method === 'dialog') {
    if (pendingOrder) event.preventDefault();
    return;
  }
  event.preventDefault();
  const data = Object.fromEntries(new FormData(form));
  const status = form.querySelector('[data-form-status]') || content.querySelector('[data-form-status]');
  const submit = form.querySelector('button[type="submit"],button:not([type])');
  if (submit) submit.disabled = true;
  try {
    if ('coupon' in form.dataset) {
      if (data.coupon.trim().toUpperCase() !== 'PLAY10') throw new Error('That discount code is unavailable.');
      coupon = 'PLAY10';
      remember('todlrs-coupon', coupon);
      cartView();
      return;
    }
    if ('newsletter' in form.dataset) {
      status.textContent = await subscribeNewsletter(data.email);
      return;
    }
    if ('track' in form.dataset) {
      const endpoint = '/api/orders/' + encodeURIComponent(data.reference.trim().toLowerCase());
      const resume = form.querySelector('[data-resume-payment]');
      resume.hidden = true;
      managedOrder = null;
      content.querySelector('[data-order-management]').hidden = true;
      const cached = await request(endpoint);
      const result = cached.can_refresh_payment ? await request(endpoint + '/refresh-payment', {}) : cached;
      if (!form.isConnected) return;
      status.textContent = statuses[result.status] || result.status;
      if (result.payment_url && result.status === 'payment_pending') {
        resume.href = result.payment_url;
        resume.hidden = false;
      }
      if (result.status === 'delivered') feedbackView(endpoint);
      else if (result.status !== 'cancelled') managementOptions(result, endpoint);
      return;
    }
    if ('feedback' in form.dataset) {
      await request(form.dataset.feedback, { phone: '+91' + data.phone, rating: Number(data.rating), comment: data.comment });
      status.textContent = 'Thank you. Your feedback was received.';
      form.dataset.submitted = 'true';
      for (const field of form.elements) field.disabled = true;
      return;
    }
    if ('manageVerify' in form.dataset && managedOrder) {
      const phone = '+91' + data.phone;
      const session = managedOrder;
      const order = await request(session.endpoint, { action: 'inspect', phone });
      const shipping = shippingRules || await request('/shipping.json');
      if (managedOrder !== session || !form.isConnected) return;
      managedOrder = { ...session, phone, revision: order.revision };
      editOrderView(order, shipping);
      return;
    }
    if ('manageEdit' in form.dataset && managedOrder) {
      const action = event.submitter?.value || 'edit';
      if (managedOrder.busy) return;
      if (action === 'cancel' && !window.confirm('Cancel this order?')) return;
      const session = managedOrder;
      session.busy = true;
      const items = Object.fromEntries(Object.entries(data).filter(([key]) => key.startsWith('item:'))
        .map(([key, units]) => [key.slice(5), Number(units)]));
      try {
        const result = await request(session.endpoint, {
          action, phone: session.phone, revision: session.revision,
          address: data.address, pin: data.pin, state: data.state,
          items: Object.keys(items).length ? items : undefined,
        });
        if (managedOrder !== session) return;
        if (action === 'cancel') {
          managedOrder = null;
          content.querySelector('[data-order-management]').hidden = true;
          content.querySelector('[data-track] [data-form-status]').textContent = 'Order cancelled.';
        } else {
          const order = await request(session.endpoint, { action: 'inspect', phone: session.phone });
          if (managedOrder !== session) return;
          session.revision = order.revision;
          editOrderView(order, shippingRules || await request('/shipping.json'));
          content.querySelector('[data-manage-edit] [data-form-status]').textContent = 'Order updated. New total ' + money(result.total / 100) + '.';
        }
      } finally {
        session.busy = false;
      }
      return;
    }
    if ('order' in form.dataset) {
      if (pendingOrder) return;
      if (!hasStock()) throw new Error('Update unavailable quantities before placing your order.');
      pendingOrder = true;
      const payload = { ...data, phone: '+91' + data.phone, coupon,
        expected_total: Math.round(amounts(data.state).total * 100), items: lines().map(product => ({
        id: product.id, units: cart[product.id],
      })) };
      const serialized = JSON.stringify(payload);
      if (serialized !== checkoutBody) {
        checkoutBody = serialized;
        checkoutKey = crypto.randomUUID();
      }
      if (data.payment_method === 'razorpay') remember('todlrs-last-order', checkoutKey);
      const result = await request('/api/orders', { ...payload, id: checkoutKey });
      if (!['cod_received', 'payment_creating', 'payment_pending', 'paid'].includes(result.status)) {
        checkoutKey = checkoutBody = undefined;
        throw new Error((statuses[result.status] || result.status) + '. Reference: ' + result.id);
      }
      remember('todlrs-last-order', result.id);
      cart = {};
      remember('todlrs-cart', cart);
      updateCount();
      checkoutKey = checkoutBody = undefined;
      if (result.payment_url && result.status === 'payment_pending') {
        location.assign(result.payment_url);
        return;
      }
      if (result.status === 'payment_creating' || result.status === 'payment_pending') {
        trackingView(result.id);
        content.querySelector('[data-form-status]').textContent = 'Your order is reserved. Check status to continue to payment.';
        return;
      }
      show('receipt', `<h2 id="dialog-title">Order received</h2>${paymentMode === 'live' ? '' : '<p>This is a preview order.</p>'}
        <p class="message">Reference <strong>${escapeHTML(result.id)}</strong></p>
        <button class="button primary message" type="button" data-open="tracking">Track order</button>`);
    }
  } catch (error) {
    if (status) status.textContent = error.message;
  } finally {
    pendingOrder = false;
    if (submit) submit.disabled = form.dataset.submitted === 'true' || ('order' in form.dataset && !hasStock());
  }
});

function updateStock(next) {
  const changed = skuCatalog.filter(product => stock[product.id] !== next[product.id]);
  stock = next;
  for (const product of changed) {
    const count = available(product.id);
    for (const button of document.querySelectorAll(`[data-add="${product.id}"]`)) {
      button.disabled = !count;
      button.textContent = count ? '+ Add' : 'Sold out';
    }
    const increment = content.querySelector(`[data-step="${product.id}"][data-delta="1"]`);
    if (increment) increment.disabled = cart[product.id] >= count;
  }
  for (const form of document.querySelectorAll('[data-product-form]')) refreshProductForm(form);
  const warning = content.querySelector('[data-stock-warning]');
  if (dialog.open && warning) {
    warning.hidden = hasStock();
    const proceed = content.querySelector('[data-checkout], [data-order] button[type="submit"]');
    if (proceed) proceed.disabled = !hasStock() || pendingOrder;
  }
}

async function refreshInventory() {
  const snapshot = await request('/api/inventory');
  paymentMode = snapshot.payment_mode;
  get('footer-razorpay').hidden = !paymentMode;
  updateStock(snapshot.stock);
}

async function initialize() {
  try {
    [catalog, shippingRules] = await Promise.all([request('/catalog.json'), request('/shipping.json')]);
    skuCatalog = catalog.flatMap(product => product.variants
      ? product.variants.map(item => ({ ...product, id: item.id, name: product.name + ' · ' + item.size }))
      : [product]);
    assortment = catalog;
    if (collectionSlug) {
      const ids = new Set(document.body.dataset.collectionProducts.split(' '));
      assortment = catalog.filter(product => ids.has(product.id));
    }
    const validIds = new Set(skuCatalog.map(product => product.id));
    for (const [id, units] of Object.entries(cart)) {
      if (!validIds.has(id) || !Number.isInteger(units) || units < 1 || units > 99) delete cart[id];
    }
    get('categories').innerHTML = ['All', ...new Set(assortment.map(product => product.category))]
      .map(group => `<button type="button" data-category="${escapeHTML(group)}">${group === 'All' ? 'All products' : escapeHTML(group)}</button>`).join('');
    if (assortment.some(product => product.badge === 'New')) {
      get('categories').insertAdjacentHTML('beforeend', '<button type="button" data-new>New arrivals</button>');
    }
    const ages = [...new Set(assortment.map(product => product.age).filter(Boolean))];
    get('age').replaceChildren(new Option('All ages', ''), ...ages.map(age => new Option(age, age)));
    get('age').disabled = !ages.length;
    updateCount();
    if (!get('shop').hidden) {
      newOnly = new URLSearchParams(location.search).get('view') === 'new';
      renderProducts();
    }
    await refreshInventory().catch(() => {});
    let fallback;
    const stream = new EventSource('/api/inventory/events');
    stream.onmessage = event => updateStock(JSON.parse(event.data));
    stream.onopen = () => { clearInterval(fallback); fallback = undefined; };
    stream.onerror = () => { fallback ??= setInterval(() => refreshInventory().catch(() => {}), 4000); };
  } catch {
    get('results').textContent = 'The catalog is temporarily unavailable. Refresh to try again.';
  }
}

const returnUrl = new URL(location.href);
const returnedOrder = returnUrl.searchParams.get('order');
if (/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(returnedOrder || '')) {
  returnUrl.searchParams.delete('order');
  history.replaceState(null, '', returnUrl);
  trackingView(returnedOrder);
  content.querySelector('[data-track]').requestSubmit();
}
const footerNewsletter = get('footer-newsletter');
footerNewsletter.addEventListener('submit', async event => {
  event.preventDefault();
  const button = footerNewsletter.querySelector('button');
  const status = footerNewsletter.querySelector('[role="status"]');
  if (button.disabled) return;
  button.disabled = true;
  status.textContent = '';
  try {
    status.textContent = await subscribeNewsletter(footerNewsletter.elements.email.value);
    footerNewsletter.reset();
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
initialize();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/service-worker.js').catch(() => {});

const contactForm = get('contact-form');
contactForm?.addEventListener('submit', async event => {
  event.preventDefault();
  const button = contactForm.querySelector('button[type="submit"]');
  if (button.disabled) return;
  const status = contactForm.querySelector('[data-contact-status]');
  button.disabled = true;
  status.textContent = '';
  try {
    await request('/api/contact', Object.fromEntries(new FormData(contactForm)));
    contactForm.reset();
    status.textContent = 'Thanks. We received your message.';
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

const locateStore = get('locate-store');
locateStore?.addEventListener('click', () => {
  const status = get('location-status');
  const link = get('location-route');
  link.hidden = true;
  if (!navigator.geolocation) {
    status.textContent = 'Location is unavailable. Use the Google Maps link and enter your starting point.';
    return;
  }
  locateStore.disabled = true;
  status.textContent = 'Waiting for your location…';
  navigator.geolocation.getCurrentPosition(position => {
    const { latitude, longitude } = position.coords;
    const query = new URLSearchParams({
      api: '1',
      origin: latitude + ',' + longitude,
      destination: get('store-location').dataset.address,
    });
    link.href = 'https://www.google.com/maps/dir/?' + query;
    link.hidden = false;
    locateStore.disabled = false;
    status.textContent = 'Directions are ready to open in Google Maps.';
  }, () => {
    locateStore.disabled = false;
    status.textContent = 'Location is unavailable. Use the Google Maps link and enter your starting point.';
  }, { timeout: 10000 });
});
