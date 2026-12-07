import asyncio
import tomllib
from pathlib import Path

from gdo.base.Application import Application
from gdo.core.GDT_Bool import GDT_Bool
from gdo.core.GDT_String import GDT_String
from gdo.net.GDT_Redirect import GDT_Redirect
from gdo.payment.PaymentModule import PaymentModule
from gdo.payment_stripe.GDO_StripeCheckout import GDO_StripeCheckout
from gdo.payment_stripe.StripeCheckout import StripeCheckout, InvalidCheckout, amount_cents, hosted_url
from gdo.payment_stripe.StripeCheckout import ORDER_TOKEN, session_id, trusted_base
from gdo.payment_stripe.audit import audit
from gdo.ui.GDT_Error import GDT_Error


class module_payment_stripe(PaymentModule):
    def gdo_dependencies(self):
        return ['payment']

    def gdo_classes(self):
        return [GDO_StripeCheckout]

    def defaults(self):
        for name in ('secret.toml', 'secrets.toml'):
            try:
                data = tomllib.loads(Path(self.file_path(name)).read_text(encoding='utf-8')).get('stripe', {})
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return {}
            return data if isinstance(data, dict) else {}
        return {}

    def gdo_module_config(self):
        defaults = self.defaults()
        return [
            GDT_Bool('stripe_enabled').not_null().initial('1' if defaults.get('enabled') is True else '0'),
            GDT_String('stripe_public_base_url').maxlen(512).initial(trusted_base(defaults.get('public_base_url'))),
        ]

    def settings(self):
        if not self.get_config_value('stripe_enabled'):
            return None
        defaults = self.defaults()
        key = defaults.get('api_key')
        secret = defaults.get('webhook_secret')
        base = trusted_base(self.get_config_val('stripe_public_base_url'))
        if (isinstance(key, str) and key.startswith(('sk_test_', 'rk_test_'))
                and isinstance(secret, str) and secret.startswith('whsec_') and base):
            return key, secret, base
        return None

    def is_configured(self):
        return self.settings() is not None

    @staticmethod
    def _bind(order, identifier):
        db = Application.db()
        if db.is_in_transaction():
            raise RuntimeError('Stripe binding needs its own transaction')
        db.begin()
        try:
            GDO_StripeCheckout.blank({'stripe_order': order.get_id(), 'stripe_session': identifier}).insert()
            order.save_val('order_processor', 'payment_stripe')
            db.commit()
        except BaseException:
            db.rollback()
            raise

    async def start_payment(self, order):
        try:
            settings = self.settings()
            token = order.gdo_val('order_token')
            bound = order.gdo_val('order_processor')
            if not settings or not ORDER_TOKEN.fullmatch(token or '') or bound not in (None, '', self.get_name):
                raise InvalidCheckout()
            key, _, base = settings
            back = f'{base}/payment_stripe.result.order.{token}.html'
            cents = amount_cents(order.gdo_val('order_price'))
            client = StripeCheckout(key)
            existing = GDO_StripeCheckout.table().get_by_aid(order.get_id())
            if existing:
                if bound != self.get_name:
                    raise InvalidCheckout()
                identifier = existing.gdo_val('stripe_session')
                data = await asyncio.to_thread(client.retrieve, identifier)
            else:
                if bound:
                    raise InvalidCheckout()
                data = await asyncio.to_thread(client.create, token, cents, order.get_title(), back)
                identifier = session_id(data.get('id'))
            if (data.get('id') != identifier or data.get('livemode') is not False
                    or data.get('mode') != 'payment' or data.get('client_reference_id') != token
                    or (data.get('metadata') or {}).get('gdo_order') != token
                    or data.get('amount_total') != cents or data.get('currency') != 'eur'):
                raise InvalidCheckout()
            if existing and data.get('status') == 'complete':
                return GDT_Redirect().href(back)
            if data.get('status') != 'open':
                audit('session_not_open', order.get_id())
                return GDT_Error().text('err_stripe_session_closed')
            target = hosted_url(data.get('url'))
            if not existing:
                self._bind(order, identifier)
                audit('session_created', order.get_id())
            return GDT_Redirect().href(target)
        except Exception:
            # Do not put an SDK error, response body, or credentials in logs or HTML.
            audit('checkout_failed', order.get_id())
            return GDT_Error().text('err_stripe_checkout')
