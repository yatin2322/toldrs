const productsPanel = document.querySelector('#products-admin');
const productList = document.querySelector('#product-list');
const editor = document.querySelector('#product-editor');
const searchProducts = document.querySelector('#product-search');
const catalogStatus = document.querySelector('#catalog-status');
const editorStatus = document.querySelector('#product-form-status');
const gallery = document.querySelector('#product-photos');
const sizes = document.querySelector('#variant-rows');
const collectionFields = document.querySelector('#catalog-collections');
let catalogData;
let editingProduct;
let photoChoices = [];
let savingProduct = false;

function renderProductList() {
  const query = searchProducts.value.trim().toLowerCase();
  const matches = catalogData.products.filter(product => [
    product.name, product.id, product.category, product.department,
    ...((product.variants || []).map(item => item.id)),
  ].some(value => value.toLowerCase().includes(query)));
  productList.replaceChildren();
  for (const product of matches) {
    const row = document.createElement('li');
    const name = document.createElement('strong');
    name.textContent = product.name;
    const meta = document.createElement('small');
    meta.textContent = [product.published ? 'Published' : 'Draft', money.format(product.price), product.category].join(' · ');
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.textContent = 'Edit';
    edit.setAttribute('aria-label', 'Edit ' + product.name);
    edit.addEventListener('click', () => openProductEditor(product));
    row.append(name, meta, edit);
    if (product.published) {
      const view = document.createElement('a');
      view.textContent = 'View';
      view.href = '/products/' + product.id;
      row.append(view);
    }
    productList.append(row);
  }
  catalogStatus.textContent = matches.length ? matches.length + ' products shown.' : 'No matching products.';
}

function closeProductEditor() {
  photoChoices.forEach(photo => { if (photo.file) URL.revokeObjectURL(photo.src); });
  photoChoices = [];
  editor.hidden = true;
}

function variantStockFields() {
  const simpleStock = document.querySelector('#product-stock');
  simpleStock.hidden = sizes.children.length > 0;
  editor.elements.stock.disabled = simpleStock.hidden;
}

function addVariant(item = {}) {
  if (sizes.children.length >= 30) {
    editorStatus.textContent = 'You can add up to 30 sizes or variants.';
    return;
  }
  const row = document.createElement('div');
  row.className = 'catalog-variant';
  row.dataset.sku = item.id || '';
  row.dataset.expected = item.id ? (catalogData.stock[item.id] ?? 0) : '';
  const nameLabel = document.createElement('label');
  nameLabel.textContent = 'Size or variant';
  const size = document.createElement('input');
  size.name = 'variant_size';
  size.value = item.size || '';
  size.maxLength = 50;
  size.required = true;
  nameLabel.append(size);
  const stockLabel = document.createElement('label');
  stockLabel.textContent = 'Variant stock';
  const count = document.createElement('input');
  count.type = 'number';
  count.name = 'variant_stock';
  count.min = '0';
  count.max = '100000';
  count.step = '1';
  count.value = item.id ? (catalogData.stock[item.id] ?? 0) : 0;
  count.required = true;
  stockLabel.append(count);
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.textContent = 'Remove variant';
  remove.addEventListener('click', () => {
    row.remove();
    variantStockFields();
  });
  row.append(nameLabel, stockLabel, remove);
  if (item.id) {
    const sku = document.createElement('small');
    sku.textContent = 'SKU ' + item.id;
    row.append(sku);
  }
  sizes.append(row);
  variantStockFields();
}

function renderPhotos() {
  gallery.replaceChildren();
  photoChoices.forEach((photo, index) => {
    const item = document.createElement('li');
    const preview = document.createElement('img');
    preview.src = photo.src;
    preview.alt = index === 0 ? 'Cover photo' : 'Product photo ' + (index + 1);
    item.append(preview);
    if (index !== 0) {
      const cover = document.createElement('button');
      cover.type = 'button';
      cover.textContent = 'Make cover';
      cover.addEventListener('click', () => {
        photoChoices.splice(index, 1);
        photoChoices.unshift(photo);
        renderPhotos();
      });
      item.append(cover);
    }
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = 'Remove photo';
    remove.addEventListener('click', () => {
      if (photo.file) URL.revokeObjectURL(photo.src);
      photoChoices.splice(index, 1);
      renderPhotos();
    });
    item.append(remove);
    gallery.append(item);
  });
}

function setCollectionChoices() {
  collectionFields.hidden = editor.elements.department.value !== 'toys';
}

function openProductEditor(product = {}) {
  if (savingProduct) return;
  closeProductEditor();
  editingProduct = product;
  editor.reset();
  sizes.replaceChildren();
  editorStatus.textContent = '';
  document.querySelector('#product-editor-title').textContent = product.id ? 'Edit product' : 'Add product';
  document.querySelector('#product-reference').textContent = product.id ? 'Product reference ' + product.id : '';
  for (const key of ['name', 'category', 'department', 'price', 'compare', 'age', 'badge', 'description']) {
    if (product[key]) editor.elements[key].value = product[key];
  }
  editor.elements.visibility.value = product.published ? 'published' : 'draft';
  editor.elements.stock.value = catalogData.stock[product.id] ?? 0;
  for (const box of collectionFields.querySelectorAll('input')) {
    box.checked = Boolean(product.collections?.includes(box.value));
  }
  setCollectionChoices();
  for (const item of product.variants || []) addVariant(item);
  variantStockFields();
  photoChoices = product.photos?.map(id => ({ id, src: '/product-photos/' + id + '.webp' })) || [];
  if (!photoChoices.length && product.image) {
    photoChoices = [{ sample: true, src: '/assets/toy-' + product.image + '.webp' }];
  }
  renderPhotos();
  editor.hidden = false;
  editor.elements.name.focus();
}

async function loadCatalog() {
  catalogData = await request('/api/admin/catalog');
  editor.elements.department.replaceChildren(new Option('Choose a department', ''),
    ...Object.entries(catalogData.departments).map(([value, label]) => new Option(label, value)));
  document.querySelector('#catalog-categories').replaceChildren(
    ...[...new Set(catalogData.products.map(product => product.category))].sort().map(name => new Option(name)));
  for (const label of collectionFields.querySelectorAll('label')) label.remove();
  for (const [id, name] of Object.entries(catalogData.collections)) {
    const label = document.createElement('label');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.value = id;
    label.append(checkbox, name);
    collectionFields.append(label);
  }
  renderProductList();
}

document.querySelector('#open-products').addEventListener('click', async () => {
  if (savingProduct) return;
  try {
    closeProductEditor();
    await loadCatalog();
    productsPanel.hidden = false;
    searchProducts.focus();
  } catch (error) {
    productsPanel.hidden = false;
    catalogStatus.textContent = error.message;
  }
});
searchProducts.addEventListener('input', () => { if (catalogData) renderProductList(); });
document.querySelector('#new-product').addEventListener('click', () => { if (catalogData) openProductEditor(); });
document.querySelector('#close-product-editor').addEventListener('click', () => { if (!savingProduct) closeProductEditor(); });
document.querySelector('#add-variant').addEventListener('click', () => addVariant());
editor.elements.department.addEventListener('change', setCollectionChoices);
editor.elements.images.addEventListener('change', event => {
  const files = [...event.target.files];
  event.target.value = '';
  if (files.some(file => file.size > 2 * 1024 * 1024 || !['image/jpeg', 'image/png', 'image/webp'].includes(file.type))) {
    editorStatus.textContent = 'Choose JPEG, PNG or WebP photos up to 2 MB each.';
    return;
  }
  const retained = photoChoices.filter(photo => !photo.sample);
  if (retained.length + files.length > 4) {
    editorStatus.textContent = 'Add up to four photos.';
    return;
  }
  photoChoices = retained.concat(files.map(file => ({ file, src: URL.createObjectURL(file) })));
  editorStatus.textContent = '';
  renderPhotos();
});

function readPhoto(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('A photo could not be read. Select it again and retry.'));
    reader.readAsDataURL(file);
  });
}

editor.addEventListener('submit', async event => {
  event.preventDefault();
  if (savingProduct) return;
  const fields = editor.elements;
  const variants = [...sizes.children].map(row => ({
    id: row.dataset.sku || undefined,
    size: row.querySelector('[name="variant_size"]').value,
    stock: row.querySelector('[name="variant_stock"]').valueAsNumber,
    expected_stock: row.dataset.expected === '' ? undefined : Number(row.dataset.expected),
  }));
  if (photoChoices.length === 0 && fields.visibility.value === 'published') {
    editorStatus.textContent = 'Add a photo before publishing.';
    return;
  }
  const button = editor.querySelector('[type="submit"]');
  savingProduct = true;
  button.disabled = true;
  editorStatus.textContent = 'Saving…';
  try {
    const { id, revision } = editingProduct;
    const result = await request('/api/admin/catalog', 'POST', {
      id, revision,
      name: fields.name.value, department: fields.department.value, category: fields.category.value,
      price: fields.price.valueAsNumber, compare: fields.compare.valueAsNumber || 0,
      age: fields.age.value, badge: fields.badge.value, description: fields.description.value,
      published: fields.visibility.value === 'published',
      collections: collectionFields.hidden ? [] : [...collectionFields.querySelectorAll('input:checked')].map(box => box.value),
      stock: fields.stock.valueAsNumber, expected_stock: catalogData.stock[id],
      sizes: variants, keep_sample: photoChoices.some(photo => photo.sample),
      photos: await Promise.all(photoChoices.filter(photo => !photo.sample).map(async photo =>
        photo.file ? { upload: await readPhoto(photo.file) } : { id: photo.id })),
    });
    document.dispatchEvent(new Event('catalog-saved'));
    closeProductEditor();
    await loadCatalog();
    catalogStatus.textContent = result.product.published ? 'Product published.' : 'Draft saved.';
    searchProducts.focus();
  } catch (error) {
    if (editor.hidden) catalogStatus.textContent = 'Product saved. Reload Products to see it.';
    else editorStatus.textContent = error.message;
  } finally {
    savingProduct = false;
    button.disabled = false;
  }
});
