import re
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from urllib.parse import urlsplit


SESSION_ID = re.compile(r'cs_test_[a-zA-Z0-9]{1,152}')
INTENT_ID = re.compile(r'pi_[a-zA-Z0-9]{1,157}')
CHARGE_ID = re.compile(r'ch_[a-zA-Z0-9]{1,157}')
ORDER_TOKEN = re.compile(r'[a-f0-9]{48}')
PAYMENT_EVENTS = frozenset({'checkout.session.completed', 'checkout.session.async_payment_succeeded'})


class InvalidCheckout(ValueError):
    pass


def amount_cents(price):
    amount = Decimal(str(price)) * 100
    if not (amount.is_finite() and amount == amount.to_integral_value() and 50 <= amount <= 99999999):
        raise InvalidCheckout()
    return int(amount)


def trusted_base(value):
    if not isinstance(value, str) or re.search(r'[\s\\\x00-\x1f]', value):
        return ''
    try:
        url = urlsplit(value)
        if (url.scheme == 'https' and url.hostname and not url.username and not url.password
                and not url.query and not url.fragment and (url.port is None or url.port == 443)
                and re.fullmatch(r'(?:/[a-zA-Z0-9_-]+)*/?', url.path)):
            return value.rstrip('/')
    except ValueError:
        pass
    return ''


def session_id(value):
    if not isinstance(value, str) or not SESSION_ID.fullmatch(value):
        raise InvalidCheckout()
    return value


def hosted_url(value):
    if not isinstance(value, str) or re.search(r'[\x00-\x20\\]', value):
        raise InvalidCheckout()
    parsed = urlsplit(value)
    if parsed.scheme != 'https' or parsed.netloc != 'checkout.stripe.com':
        raise InvalidCheckout()
    return value


def capture_fields(session, expected_session, order):
    cents = amount_cents(order.gdo_val('order_price'))
    token = order.gdo_val('order_token')
    if (session.get('id') != expected_session or session.get('livemode') is not False
            or session.get('mode') != 'payment' or session.get('status') != 'complete'
            or session.get('payment_status') != 'paid' or session.get('currency') != 'eur'
            or session.get('amount_total') != cents or session.get('client_reference_id') != token
            or (session.get('metadata') or {}).get('gdo_order') != token):
        raise InvalidCheckout()
    intent = session.get('payment_intent')
    if (not isinstance(intent, dict) or not INTENT_ID.fullmatch(str(intent.get('id', '')))
            or intent.get('livemode') is not False or intent.get('status') != 'succeeded'
            or intent.get('amount_received') != cents or intent.get('currency') != 'eur'):
        raise InvalidCheckout()
    charge = intent.get('latest_charge')
    if (not isinstance(charge, dict) or not CHARGE_ID.fullmatch(str(charge.get('id', '')))
            or charge.get('livemode') is not False or charge.get('paid') is not True
            or charge.get('captured') is not True or charge.get('currency') != 'eur'
            or charge.get('amount_captured') != cents or charge.get('payment_intent') != intent['id']
            or type(charge.get('created')) is not int):
        raise InvalidCheckout()
    return charge['id'], datetime.fromtimestamp(charge['created'], timezone.utc), Decimal(cents) / 100


def local_capture_id(charge_id):
    return charge_id if len(charge_id) <= 64 else sha256(charge_id.encode('ascii')).hexdigest()


class StripeCheckout:
    def __init__(self, key):
        import stripe
        self.sdk = stripe
        self.sessions = stripe.StripeClient(
            key, http_client=stripe.RequestsClient(timeout=10), max_network_retries=1,
        ).v1.checkout.sessions

    def create(self, token, amount, title, back):
        if not ORDER_TOKEN.fullmatch(token):
            raise InvalidCheckout()
        return self.sessions.create({
            'mode': 'payment',
            'payment_method_types': ['card'],
            'client_reference_id': token,
            'metadata': {'gdo_order': token},
            'line_items': [{'quantity': 1, 'price_data': {
                'currency': 'eur', 'unit_amount': amount, 'product_data': {'name': title[:120]},
            }}],
            'success_url': back, 'cancel_url': back,
        }, options={'idempotency_key': 'pygdo-stripe-checkout-' + token}).to_dict()

    def retrieve(self, identifier, *, expand=False):
        return self.sessions.retrieve(session_id(identifier), {
            'expand': ['payment_intent.latest_charge'],
        } if expand else {}).to_dict()

    def event(self, body, signature, secret):
        try:
            return self.sdk.Webhook.construct_event(body, signature, secret).to_dict()
        except (ValueError, self.sdk.SignatureVerificationError) as error:
            raise InvalidCheckout() from error
