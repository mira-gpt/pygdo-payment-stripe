# PyGDO Payment Stripe

A EUR card processor using Stripe-hosted Checkout. It plugs
into the existing Payment checkout and can be used by a Shop order or any
other PyGDO orderable. No card data touches PyGDO. The installed module
offers Stripe only for orders in the selected environment, when it has valid credentials.
It defaults to Sandbox. Wallets, Klarna, refunds, fees, and payouts are not included.

## Setup

1. Clone this repo under `gdo/payment_stripe`, install its Python requirements
   in the web environment, and install the module through the PyGDO installer.
   PyGDO core must provide the bounded raw POST hook
   `Method.gdo_raw_post_limit()` in the web entry point. The Payment module
   must include the payment journal schema and serialized processor selection.
   Apply these prerequisites before offering Stripe at checkout.
2. Copy `secret.example.toml` to `secret.toml` (or use `secrets.toml`).
   Set the public HTTPS base URL under `[stripe]`. Put the secret API key
   and signing secret (`whsec_…`) from each environment in its own section:
   `[stripe.sandbox]` accepts `sk_test_…` or `rk_test_…`, while
   `[stripe.live]` accepts `sk_live_…` or `rk_live_…`.
   Hosted Checkout does not need a publishable key. The original flat
   `[stripe]` credentials still work for Sandbox only.
   Protect the file so only the web service and the operator can read it.
   Both local filenames are ignored by Git. `secret.toml` takes precedence
   if both exist. The file supplies the initial public base URL. Credentials
   themselves are read from the file, never saved
   in PyGDO's configuration database.
3. In the Stripe environment you use, add an HTTPS webhook destination at
   `/payment_stripe.webhook.html` under that base URL. Subscribe to
   `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
   `checkout.session.expired` and `checkout.session.async_payment_failed`.
   See [Stripe's fulfillment guide](https://docs.stripe.com/checkout/fulfillment.md?ui=full-page)
   and [webhook signature troubleshooting](https://docs.stripe.com/webhooks/signature).
4. Select **Sandbox** in the Stripe and Payment modules and configure Shop's
   digital fixture. Sign in as staff. Close Checkout before it redirects back after a
   successful test payment and resend the webhook. Verify one sandbox capture
   entry, one transition to paid, and no commercial fulfillment. Test a
   declined payment and a cancelled Checkout as well.

## Switching to Live

Configure the Live API key and Live webhook signing secret, and select **Live**
in the module configuration only when ready to accept real payments. There is
no separate enable setting. A Checkout Session remains in its original
environment and cannot be reopened or fulfilled through the other mode.
The webhook only processes the selected environment, so finish or expire
outstanding sessions and let their webhooks settle before switching a site.
Use separate PyGDO instances if you need to test alongside a live shop.

## Payment and audit

The browser return displays order state and cannot mark an order paid.
A verified expired or terminally failed, unpaid session releases a pending
Shop order's stock and coupon holds and cancels that order. Stale or repeated
events do not release paid stock. A later verified capture on a cancelled Shop
order is journaled and sent to manual review, never automatically fulfilled.
A signed webhook looks up the bound session and retrieves its payment
from Stripe. It verifies the selected environment, session, order reference,
amount, EUR currency, and captured charge. The journal stores the Charge ID
and Checkout Session ID; order completion handles repeat deliveries.
If fulfillment fails after journaling, the endpoint responds with a retryable
error. The journal separates Sandbox from Live. Never repurpose either
environment's journal account slot for a different Stripe account.

An order stays bound to its processor once a session is issued. An expired
Stripe session is not replaced on the same order. Check the original order
before offering the customer a new one.

UTC audit files are written to `protected/logs/YYYYmmdd_stripe.log` if
writable by the web worker. They contain outcome labels and local order IDs
only, never keys, signatures, Stripe payloads, or card information.
