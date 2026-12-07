# PyGDO Payment Stripe

A **sandbox-only** EUR card processor using Stripe-hosted Checkout. It plugs
into the existing Payment checkout and can be used by a Shop order or any
other PyGDO orderable. No card data touches PyGDO. The module defaults to off.
Live keys, wallets, Klarna, refunds, fees, and payouts are outside this first version.

## Sandbox setup

1. Clone this repo under `gdo/payment_stripe`, install its Python requirements
   in the web environment, and install the module through the PyGDO installer.
   PyGDO core must provide the bounded raw POST hook
   `Method.gdo_raw_post_limit()` in the web entry point. The Payment module
   must include the payment journal schema and serialized processor selection.
   Apply these prerequisites before enabling Stripe.
2. Copy `secret.example.toml` to `secret.toml` (or use `secrets.toml`).
   Set the public HTTPS base URL, a sandbox **secret API key** (`sk_test_…`
   or an appropriately scoped `rk_test_…`), and the signing secret
   (`whsec_…`) for this webhook. Do not copy any live keys or a
   publishable `pk_test_…` key. The latter is not needed for hosted Checkout.
   Protect the file so only the web service and the operator can read it.
   Both local filenames are ignored by Git. `secret.toml` takes precedence
   if both exist. The file supplies initial values for the public base URL and
   enabled flag; credentials themselves are read from the file, never saved
   in PyGDO's configuration database.
3. In the Stripe sandbox, add an HTTPS webhook destination at
   `/payment_stripe.webhook.html` under that base URL. Subscribe to
   `checkout.session.completed` and `checkout.session.async_payment_succeeded`.
   See [Stripe's fulfillment guide](https://docs.stripe.com/checkout/fulfillment.md?ui=full-page)
   and [webhook signature troubleshooting](https://docs.stripe.com/webhooks/signature).
4. Enable Stripe in the module configuration (or use `enabled = true` as
   its initial default before installation). Use a test order of at least
   €0.50. Close Checkout before it redirects back after a successful test
   payment and resend the webhook. Verify one capture entry and one
   fulfillment. Test a declined payment and a cancelled Checkout as well.

## Payment and audit

The browser return displays order state and cannot mark an order paid.
A signed webhook looks up the bound session and retrieves its payment
from Stripe. It verifies the sandbox environment, session, order reference,
amount, EUR currency, and captured charge. The journal stores the Charge ID
and Checkout Session ID; order completion handles repeat deliveries.
If fulfillment fails after journaling, the endpoint responds with a retryable
error. Never repurpose the journal account slot for a different Stripe account.

An order stays bound to its processor once a session is issued. An expired
Stripe session is not replaced on the same order. Check the original order
before offering the customer a new one.

UTC audit files are written to `protected/logs/YYYYmmdd_stripe.log` if
writable by the web worker. They contain outcome labels and local order IDs
only, never keys, signatures, Stripe payloads, or card information.
