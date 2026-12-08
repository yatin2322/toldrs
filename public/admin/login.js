const form = document.querySelector('#owner-login');
const status = form.querySelector('[role="status"]');
const button = form.querySelector('button');
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (button.disabled) return;
  button.disabled = true;
  status.textContent = '';
  try {
    const response = await fetch(form.action, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: form.elements.password.value }),
    });
    form.reset();
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    location.replace('/admin/');
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
