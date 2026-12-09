import hashlib
import hmac
import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from gdo.base.Application import Application
from gdo.base.Render import Mode
from gdo.payment_stripe.StripeCheckout import InvalidCheckout, StripeCheckout, capture_fields, hosted_url
from gdo.payment_stripe.audit import audit
from gdo.payment_stripe.method.stripe import stripe
from gdo.payment_stripe.method.webhook import webhook
from gdo.payment_stripe.module_payment_stripe import StripeSettings, module_payment_stripe


TOKEN = 'a' * 48
SESSION = 'cs_test_ab123'
LIVE_SESSION = 'cs_live_ab123'
INTENT = 'pi_ab123'
CHARGE = 'ch_ab123'
WEBHOOK_MODULE = 'gdo.payment_stripe.method.webhook'


def order_mock():
    order = MagicMock()
    order.get_id.return_value = '7'
    order.gdo_val.side_effect = {
        'order_price': '12.30', 'order_token': TOKEN, 'order_processor': 'payment_stripe',
    }.get
    order.payment_environment.return_value = 'sandbox'
    order.complete = AsyncMock()
    return order


def paid_session():
    return {
        'id': SESSION, 'livemode': False, 'mode': 'payment', 'status': 'complete',
        'payment_status': 'paid', 'currency': 'eur', 'amount_total': 1230,
        'client_reference_id': TOKEN, 'metadata': {'gdo_order': TOKEN},
        'payment_intent': {
            'id': INTENT, 'livemode': False, 'status': 'succeeded',
            'currency': 'eur', 'amount_received': 1230,
            'latest_charge': {
                'id': CHARGE, 'livemode': False, 'paid': True, 'captured': True,
                'currency': 'eur', 'amount_captured': 1230, 'payment_intent': INTENT, 'created': 1760000000,
            },
        },
    }


def live_session():
    data = dict(paid_session(), id=LIVE_SESSION, livemode=True)
    data['payment_intent']['livemode'] = True
    data['payment_intent']['latest_charge']['livemode'] = True
    return data


def settings(environment='sandbox'):
    mode = 'live' if environment == 'live' else 'test'
    return StripeSettings(environment, f'sk_{mode}_example', f'whsec_{mode}', 'https://shop.example.invalid')


class StripePolicyTest(unittest.TestCase):
    def test_checkout_only_offers_stripe_for_eligible_orders(self):
        processor = module_payment_stripe()
        order = MagicMock()
        order.payment_environment.return_value = 'sandbox'
        with patch.object(processor, 'payment_environment', return_value='sandbox'):
            for value, expected in (('0.49', False), ('0.50', True), ('12.30', True),
                                    ('1000000.00', False), ('broken', False)):
                with self.subTest(amount=value):
                    order.gdo_val.return_value = value
                    self.assertEqual(expected, processor.supports_order(order))
            order.gdo_val.return_value = '12.30'
            order.payment_environment.return_value = 'live'
            self.assertFalse(processor.supports_order(order))

    def test_settings_keep_flat_legacy_keys_for_sandbox_only(self):
        mod = module_payment_stripe()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'secrets.toml'
            path.write_text('[stripe]\nenabled = false\npublic_base_url = "https://shop.example.invalid/"\n'
                            'api_key = "sk_test_example"\nwebhook_secret = "whsec_example"\n')
            with (patch.object(mod, 'file_path', side_effect=lambda name: str(Path(directory) / name)),
                  patch.object(Application, 'get_mode', return_value=Mode.render_html),
                  patch.object(mod, 'get_config_val', side_effect={
                      'stripe_environment': 'sandbox', 'stripe_public_base_url': 'https://shop.example.invalid',
                  }.get)):
                defaults = {field.get_name(): field.get_initial() for field in mod.gdo_module_config()}
                self.assertEqual({'stripe_environment': 'sandbox', 'stripe_public_base_url': 'https://shop.example.invalid',
                                  'stripe_brand_handle': None}, defaults)
                self.assertTrue(mod.is_configured())
                path.write_text(path.read_text().replace('sk_test_', 'sk_live_'))
                self.assertFalse(mod.is_configured())

    def test_stripe_command_links_to_the_configured_handle(self):
        mod = MagicMock()
        self.assertEqual('stripe', stripe.gdo_trigger())
        with (patch.object(Application, 'get_mode', return_value=Mode.render_txt),
              patch.object(stripe, 'gdo_module', return_value=mod),
              patch.object(stripe, 'reply') as reply):
            command = stripe()
            for value, expected in ((' @gizmore ', '@gizmore'), ('gizmore', '@gizmore'), ('a/b?#', '@a%2Fb%3F%23')):
                with self.subTest(value=value):
                    mod.get_config_val.return_value = value
                    command.gdo_execute()
                    mod.get_config_val.assert_called_with('stripe_brand_handle')
                    reply.assert_called_with('msg_stripe_brand_handle', (f'https://stripe.com/{expected}',))
            for value in (None, '', ' @ '):
                mod.get_config_val.return_value = value
                command.gdo_execute()
                reply.assert_called_with('msg_stripe_brand_handle_missing')

    def test_selected_environment_uses_its_own_credentials(self):
        mod = module_payment_stripe()
        values = {'stripe_environment': 'sandbox', 'stripe_public_base_url': 'https://shop.example.invalid'}
        creds = {
            'sandbox': {'api_key': 'sk_test_example', 'webhook_secret': 'whsec_test'},
            'live': {'api_key': 'sk_live_example', 'webhook_secret': 'whsec_live'},
        }
        with (patch.object(mod, 'get_config_val', side_effect=values.get),
              patch.object(mod, 'defaults', return_value=creds)):
            self.assertEqual(settings(), mod.settings())
            values['stripe_environment'] = 'live'
            self.assertEqual(settings('live'), mod.settings())
            creds['live']['api_key'] = 'sk_test_example'
            self.assertIsNone(mod.settings())
            del creds['live']
            creds.update(api_key='sk_live_example', webhook_secret='whsec_live')
            self.assertIsNone(mod.settings())

    def test_only_exact_stripe_checkout_host_is_permitted(self):
        self.assertEqual('https://checkout.stripe.com/c/pay/test', hosted_url('https://checkout.stripe.com/c/pay/test'))
        for value in ('http://checkout.stripe.com/', 'https://checkout.stripe.com.evil.invalid/',
                      'https://checkout.stripe.com@evil.invalid/', 'https://checkout.stripe.com:8080/'):
            with self.subTest(value=value), self.assertRaises(InvalidCheckout):
                hosted_url(value)

    def test_capture_requires_matching_session_order_amount_currency_and_test_mode(self):
        self.assertEqual(CHARGE, capture_fields(paid_session(), SESSION, order_mock(), 'sandbox')[0])
        for key, wrong in (('amount_total', 999), ('currency', 'usd'), ('livemode', True),
                           ('payment_status', 'unpaid'), ('client_reference_id', 'wrong')):
            with self.subTest(key=key), self.assertRaises(InvalidCheckout):
                capture_fields(dict(paid_session(), **{key: wrong}), SESSION, order_mock(), 'sandbox')

    def test_live_capture_rejects_non_live_charge(self):
        data = live_session()
        self.assertEqual(CHARGE, capture_fields(data, LIVE_SESSION, order_mock(), 'live')[0])
        data['payment_intent']['latest_charge']['livemode'] = False
        with self.assertRaises(InvalidCheckout):
            capture_fields(data, LIVE_SESSION, order_mock(), 'live')

    @unittest.skipUnless(importlib.util.find_spec('stripe'), 'Stripe SDK is not installed')
    def test_sdk_signature_covers_original_bytes(self):
        client = StripeCheckout('sk_test_example', 'sandbox')
        body = b'{ "object": "event", "id": "evt_test", "livemode": false }\n'
        timestamp = int(time.time())
        digest = hmac.new(b'whsec_example', str(timestamp).encode() + b'.' + body, hashlib.sha256).hexdigest()
        header = f't={timestamp},v1={digest}'
        self.assertEqual('evt_test', client.event(body, header, 'whsec_example')['id'])
        with self.assertRaises(InvalidCheckout):
            client.event(body.strip(), header, 'whsec_example')

    def test_audit_file_contains_only_outcome_and_order(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Application, 'file_path', return_value=directory):
            audit('webhook_fulfilled', '7')
            paths = list(Path(directory).glob('????????_stripe.log'))
            self.assertEqual(1, len(paths))
            self.assertRegex(paths[0].read_text(), r'^[-0-9:T+]+ webhook_fulfilled order=7\n$')
            self.assertEqual(0o600, paths[0].stat().st_mode & 0o777)


class StripeWebhookTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.method = object.__new__(webhook)
        self.event = {'type': 'checkout.session.completed', 'livemode': False,
                      'data': {'object': {'id': SESSION}}}
        env = {'pygdo.raw_body': b'{ "signed": "original bytes" }\n',
               'CONTENT_TYPE': 'application/json', 'HTTP_STRIPE_SIGNATURE': 'signed'}
        self.enterContext(patch.object(Application, 'IS_HTTP', True))
        self.enterContext(patch.object(Application, 'is_tls', return_value=True))
        self.enterContext(patch.object(Application, 'get_request_method', return_value='POST'))
        self.enterContext(patch.object(Application, 'environ', side_effect=env.get))
        self.enterContext(patch(f'{WEBHOOK_MODULE}.audit'))
        mod = self.enterContext(patch(f'{WEBHOOK_MODULE}.module_payment_stripe.instance'))
        self.module = mod.return_value
        self.module.settings.return_value = settings()
        self.stripe = self.enterContext(patch(f'{WEBHOOK_MODULE}.StripeCheckout')).return_value
        self.stripe.event.return_value = self.event
        self.stripe.retrieve.return_value = paid_session()
        self.binding = self.enterContext(patch(f'{WEBHOOK_MODULE}.GDO_StripeCheckout.table')).return_value
        self.binding.get_by_vals.return_value.gdo_val.return_value = '7'
        self.order = order_mock()
        table = self.enterContext(patch(f'{WEBHOOK_MODULE}.GDO_Order.table')).return_value
        table.get_by_aid.return_value = self.order
        self.record = self.enterContext(patch(f'{WEBHOOK_MODULE}.PaymentJournal.record'))

    async def test_no_browser_return_and_duplicate_deliveries_share_one_capture(self):
        movements, fulfilments = {}, set()

        def append_once(**movement):
            return movements.setdefault(movement['reference'], movement)

        async def fulfil_once(capture, *, environment):
            self.assertEqual('sandbox', environment)
            new = capture not in fulfilments
            fulfilments.add(capture)
            return new

        self.record.side_effect = append_once
        self.order.complete.side_effect = fulfil_once
        for _ in range(2):
            response = await self.method.gdo_execute()
            self.assertEqual('200 OK', response.status)
        self.assertEqual(1, len(movements))
        self.assertEqual({CHARGE}, fulfilments)
        self.assertEqual(SESSION, movements[CHARGE]['evidence'])
        self.assertEqual('12.3', str(movements[CHARGE]['amount']))
        self.stripe.event.assert_called_with(b'{ "signed": "original bytes" }\n', 'signed', 'whsec_test')

    async def test_sandbox_webhook_cannot_fulfil_in_live_mode(self):
        self.module.settings.return_value = settings('live')
        self.assertEqual('400 Bad Request', (await self.method.gdo_execute()).status)
        self.binding.get_by_vals.assert_not_called()
        self.order.complete.assert_not_awaited()

    async def test_live_webhook_uses_live_journal_and_signing_secret(self):
        self.module.settings.return_value = settings('live')
        self.order.payment_environment.return_value = 'live'
        self.stripe.event.return_value = {
            'type': 'checkout.session.completed', 'livemode': True,
            'data': {'object': {'id': LIVE_SESSION}},
        }
        self.stripe.retrieve.return_value = live_session()
        self.assertEqual('200 OK', (await self.method.gdo_execute()).status)
        self.record.assert_called_once()
        self.assertEqual('live', self.record.call_args.kwargs['environment'])
        self.stripe.event.assert_called_once_with(b'{ "signed": "original bytes" }\n', 'signed', 'whsec_live')
        self.order.complete.assert_awaited_once_with(CHARGE, environment='live')

    async def test_signed_sandbox_event_never_touches_a_live_order(self):
        self.order.payment_environment.return_value = 'live'
        self.assertEqual('400 Bad Request', (await self.method.gdo_execute()).status)
        self.stripe.retrieve.assert_not_called()
        self.record.assert_not_called()
        self.order.complete.assert_not_awaited()

    async def test_invalid_signature_never_looks_up_or_fulfils_order(self):
        self.stripe.event.side_effect = InvalidCheckout()
        self.assertEqual('400 Bad Request', (await self.method.gdo_execute()).status)
        self.binding.get_by_vals.assert_not_called()
        self.record.assert_not_called()
        self.order.complete.assert_not_awaited()

    async def test_unpaid_event_cannot_fulfil(self):
        self.stripe.retrieve.return_value = dict(paid_session(), payment_status='unpaid')
        response = await self.method.gdo_execute()
        self.assertEqual('pending', json.loads(response.body)['status'])
        self.record.assert_not_called()
        self.order.complete.assert_not_awaited()

    async def test_expired_unpaid_session_releases_hold_without_recording_payment(self):
        self.event['type'] = 'checkout.session.expired'
        self.stripe.retrieve.return_value = dict(paid_session(), status='expired',
                                                 payment_status='unpaid', payment_intent=None)
        self.order.release_payment_hold.side_effect = [True, False]
        for expected in ('released', 'ignored'):
            response = await self.method.gdo_execute()
            self.assertEqual({'status': expected}, json.loads(response.body))
        self.order.release_payment_hold.assert_called_with('payment_stripe')
        self.record.assert_not_called()
        self.order.complete.assert_not_awaited()

    async def test_async_failure_releases_only_terminal_unpaid_checkout(self):
        self.event['type'] = 'checkout.session.async_payment_failed'
        session = paid_session()
        intent = session['payment_intent']
        self.stripe.retrieve.return_value = session
        self.assertEqual({'status': 'ignored'}, json.loads((await self.method.gdo_execute()).body))
        session['payment_status'] = 'unpaid'
        intent.update(status='processing', amount_received=0)
        self.assertEqual({'status': 'ignored'}, json.loads((await self.method.gdo_execute()).body))
        self.order.release_payment_hold.assert_not_called()
        intent['status'] = 'requires_payment_method'
        self.order.release_payment_hold.return_value = True
        self.assertEqual({'status': 'released'}, json.loads((await self.method.gdo_execute()).body))
        self.record.assert_not_called()

    async def test_failed_event_with_wrong_order_reference_cannot_release(self):
        self.event['type'] = 'checkout.session.expired'
        self.stripe.retrieve.return_value = dict(paid_session(), status='expired', payment_status='unpaid',
                                                 payment_intent=None, client_reference_id='b' * 48)
        self.assertEqual('400 Bad Request', (await self.method.gdo_execute()).status)
        self.order.release_payment_hold.assert_not_called()

    async def test_api_or_fulfilment_failure_is_retryable(self):
        self.order.complete.side_effect = RuntimeError('private diagnostic')
        response = await self.method.gdo_execute()
        self.assertEqual('503 Service Unavailable', response.status)
        self.assertEqual({'status': 'retry'}, json.loads(response.body))
        self.record.assert_called_once()


class StripeStartTest(unittest.IsolatedAsyncioTestCase):
    async def test_creation_binds_before_redirect_and_retry_reuses_session(self):
        mod = module_payment_stripe()
        order = order_mock()
        order.get_title.return_value = 'Test purchase'
        values = {'order_price': '12.30', 'order_token': TOKEN, 'order_processor': None}
        order.gdo_val.side_effect = values.get
        data = dict(paid_session(), status='open', payment_status='unpaid',
                    url='https://checkout.stripe.com/c/pay/test')
        target = 'gdo.payment_stripe.module_payment_stripe'
        with (patch.object(mod, 'settings', return_value=settings()) as config,
              patch(f'{target}.GDO_StripeCheckout.table') as table,
              patch(f'{target}.StripeCheckout') as stripe,
              patch(f'{target}.GDT_Redirect') as redirect,
              patch(f'{target}.audit'),
              patch.object(mod, '_bind') as bind):
            table.return_value.get_by_aid.return_value = None
            stripe.return_value.create.return_value = data
            redirect.return_value.href.side_effect = lambda _: bind.assert_called_once_with(order, SESSION)
            await mod.start_payment(order)
            self.assertEqual((TOKEN, 1230, 'Test purchase'), stripe.return_value.create.call_args.args[:3])
            self.assertTrue(stripe.return_value.create.call_args.args[3].startswith('https://shop.example.invalid/'))
            values['order_processor'] = 'payment_stripe'
            table.return_value.get_by_aid.return_value = MagicMock()
            table.return_value.get_by_aid.return_value.gdo_val.return_value = SESSION
            stripe.return_value.retrieve.return_value = data
            await mod.start_payment(order)
            stripe.return_value.create.assert_called_once()
            stripe.return_value.retrieve.assert_called_once_with(SESSION)
            config.return_value = settings('live')
            with patch(f'{target}.GDT_Error') as error:
                await mod.start_payment(order)
                error.return_value.text.assert_called_once_with('err_stripe_checkout')
            stripe.return_value.create.assert_called_once()
            stripe.return_value.retrieve.assert_called_once_with(SESSION)
