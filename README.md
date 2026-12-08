# Todlrs storefront preview

With Python 3.11 or newer, install dependencies with `python -m pip install -r requirements.txt`, then run `python server.py`. The storefront runs on port 3000. Admin screens are under `/admin/`. Configure the owner password hash to enable inventory adjustments and fulfillment. The SQLite database begins with 20 units per sample product.

The catalog, prices, shipping threshold, and welcome code are demonstration values in INR. The storefront uses generated illustrative photography. Use fictional checkout details. Newsletter signup stores a test email and applies PLAY10. It is not connected to a mailing service.

Orders are priced server-side. Stock changes stream to shoppers and stock is deducted in a transaction. References support order lookup without exposing customer or delivery details. Staff can advance an order through packing, dispatch and delivery. Razorpay uses the hosted gateway and signed webhooks. Test mode is the default.

## Owner sign-in

In a private terminal, run `python owner_auth.py` and enter a unique password of at least 14 characters when prompted. Add the resulting hash to the server secret `SHOP_ADMIN_PASSWORD_HASH` and restart the app. Keep the password and hash private. Alternatively, set `SHOP_ADMIN_PASSWORD_HASH_FILE` to the path of a restricted file outside the public directory. Open `/admin/` over HTTPS or use **Admin sign-in** in the storefront footer. There is one owner credential, with no public registration. A new sign-in replaces the previous session, and sessions expire after eight hours or when the server restarts. To change the password, generate a new hash, update the secret and restart.

## Razorpay checkout

1. Configure `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` through the deployment's server-side secret store. Test keys start with `rzp_test_`. Set `RAZORPAY_WEBHOOK_SECRET` to the secret configured for the webhook in Razorpay.
2. Expose `https://<store-host>/api/payments/razorpay/webhook` to Razorpay and subscribe to `payment_link.paid`, `payment_link.expired`, and `payment_link.cancelled`. Set `SHOP_PUBLIC_URL` to the store's HTTPS origin for the return from Razorpay. The authenticated Cloud preview cannot receive external webhooks. Use a publicly reachable test deployment to verify the complete lifecycle.
3. Place a test order and complete it on Razorpay. Check the status from the return page or from **Track order**. Shoppers can resume an unpaid link there. Status checks can recover a pending payment through Razorpay's API when a webhook is delayed.

The app calculates totals and reserves stock on the server. Payment is confirmed using a signed Razorpay webhook or a server-to-server status lookup. The browser return alone cannot mark an order paid. An authenticated expiry or cancellation restores inventory. An ambiguous gateway response retains its order reference and reservation until verified.

After the test flow passes and the store has its live catalog, shipping configuration and public HTTPS deployment, use matching live credentials, a live-mode webhook and explicitly set `RAZORPAY_MODE=live`. The server requires an HTTPS `SHOP_PUBLIC_URL` and `rzp_live_` key for live mode. Keep test and live deployments and their databases separate.

## Departments, sizes and homepage editing

`public/catalog.json` seeds sample products and size SKUs. After setup, the **Products** editor at `/admin/` is the source of truth. Use it to add or edit products, set selling price and MRP in whole rupees, manage stock and size variants, upload up to four photos (2 MB each), and switch between Draft and Published. Catalog records and normalized WebP uploads are stored in the same SQLite database as stock and orders. Back up that database to preserve both product details and photos. A sized garment has a separate stock count for each size. Existing order totals and item snapshots do not change when a product is edited. `public/storefront.json` defines the default home sections, department cards and toy collections. The admin page can reorder the homepage sections and edit their headings, hero copy, and homepage search metadata. Changes are stored in SQLite. Sign in as the owner before loading the editor.

Product and collection routes render readable HTML on the server. The private preview asks search engines not to index it. On a production deployment, set `SHOP_PUBLIC_URL` to the canonical HTTPS origin so the storefront emits canonical URLs, social metadata, Product/ProductGroup structured data, and a sitemap. The frontend serves local fonts and WebP images, loads catalog images lazily, picks a responsive hero size and caches static assets.

The information pages are under `information/`. Contact submissions are stored in SQLite and available through **View contact messages** on the authenticated admin page. The form does not send email notifications.

Shipping rules are in `public/shipping.json`. Orders from ₹1,499 in merchandise before discounts ship free. Below that threshold, the delivery charge is ₹60 within Uttar Pradesh and ₹90 elsewhere in India. Checkout uses the selected delivery state or union territory, and the server includes the charge in the order total before creating a Razorpay payment link.

The Christmas homepage appears during December in India time. The Contact page offers Google Maps directions to the business address, with browser location used only on request to build a directions link. Customers can use **Track an order** with their order reference and checkout mobile number to edit or cancel cash-on-delivery orders before packing. Edits can revise existing quantities and delivery details, and the server recalculates shipping and stock. For prepaid orders and orders already being processed, customers are directed to support.

## Order email, SMS and feedback

Add these variables through the host's secret settings. Use a verified sending address at your email provider, such as `support@todlrs.in`, after setting up the mailbox and sender authentication.

- Email: `SHOP_SMTP_HOST`, `SHOP_SMTP_USER`, `SHOP_SMTP_PASSWORD`, `SHOP_EMAIL_FROM`, and optional `SHOP_SMTP_PORT`. Port 587 (default) uses STARTTLS and port 465 uses implicit TLS.
- SMS: `SHOP_MSG91_AUTH_KEY` and `SHOP_MSG91_TEMPLATE_ID`. Register the business, sender ID and transactional or service template under the applicable DLT requirements, then map the approved template in MSG91. Configure variables named `reference` (last eight characters of the order reference) and `status` (order state). For example, the approved template could read “Todlrs order {#var#} update: {#var#}.” Match the content and variable mapping to your actual approval.
- Set `SHOP_PUBLIC_URL=https://todlrs.in` after HTTPS is active so emails include a link to order tracking. The delivered email links to the same page, where shoppers can leave a rating and optional comment using their checkout phone number.

The app queues updates when COD orders are confirmed, Razorpay payments are verified, COD orders are edited or cancelled, or staff mark orders as packing, dispatched or delivered. Each configured channel sends independently and retries failed sends. Enable and test the channels before taking real orders. Events that occur while a channel is unconfigured do not generate messages for that channel. The admin **Feedback & updates** screen displays private ratings and notification counts. A provider accepting a message does not guarantee inbox or handset delivery.
