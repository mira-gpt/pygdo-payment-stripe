import asyncio

from gdo.base.Application import Application
from gdo.base.GDT_RawResponse import GDT_RawResponse
from gdo.base.Method import Method
from gdo.payment.GDO_Order import GDO_Order
from gdo.payment.PaymentJournal import PaymentJournal
from gdo.payment_stripe.GDO_StripeCheckout import GDO_StripeCheckout
from gdo.payment_stripe.StripeCheckout import FAILURE_EVENTS, PAYMENT_EVENTS, InvalidCheckout, StripeCheckout
from gdo.payment_stripe.StripeCheckout import capture_fields, local_capture_id, session_id, terminal_unpaid
from gdo.payment_stripe.audit import audit
from gdo.payment_stripe.module_payment_stripe import module_payment_stripe


class webhook(Method):
    def gdo_method_hidden(self):
        return True

    def gdo_connectors(self):
        return 'web'

    def gdo_raw_post_limit(self):
        return 262144

    def gdo_transactional(self):
        # Record the movement and fulfil the order in their own transactions.
        return False

    @staticmethod
    def response(name, status='200 OK'):
        return GDT_RawResponse.json({'status': name}, status=status)

    async def gdo_execute(self):
        if not (Application.IS_HTTP and Application.is_tls()):
            return self.response('https_required', '403 Forbidden')
        if Application.get_request_method() != 'POST':
            Application.header('Allow', 'POST')
            return self.response('post_required', '405 Method Not Allowed')
        raw = Application.environ('pygdo.raw_body')
        signature = Application.environ('HTTP_STRIPE_SIGNATURE') or Application.get_client_header('stripe-signature')
        content_type = Application.environ('CONTENT_TYPE') or Application.get_client_header('content-type', '')
        if (not isinstance(raw, bytes) or not raw or len(raw) > self.gdo_raw_post_limit()
                or not signature or content_type.partition(';')[0].strip().lower() != 'application/json'):
            audit('webhook_bad_request')
            return self.response('invalid_request', '400 Bad Request')
        order_id = None
        try:
            settings = module_payment_stripe.instance().settings()
            if not settings:
                return self.response('not_configured', '503 Service Unavailable')
            environment = settings.environment
            client = StripeCheckout(settings.api_key, environment)
            event = client.event(raw, signature, settings.webhook_secret)
            if event.get('livemode') is not settings.livemode or event.get('account'):
                raise InvalidCheckout()
            event_type = event.get('type')
            if event_type not in PAYMENT_EVENTS | FAILURE_EVENTS:
                return self.response('ignored')
            identifier = session_id(event['data']['object'].get('id'), environment)
            binding = GDO_StripeCheckout.table().get_by_vals({'stripe_session': identifier})
            if binding is None:
                # The endpoint can receive events for other apps on this account.
                return self.response('ignored')
            order_id = binding.gdo_val('stripe_order')
            order = GDO_Order.table().get_by_aid(order_id)
            if (not order or order.gdo_val('order_processor') != 'payment_stripe'
                    or order.payment_environment() != environment):
                raise InvalidCheckout()
            session = await asyncio.to_thread(client.retrieve, identifier, expand=True)
            if event_type in FAILURE_EVENTS:
                if not terminal_unpaid(event_type, session, identifier, order, environment):
                    return self.response('ignored')
                if order.release_payment_hold('payment_stripe'):
                    audit('webhook_hold_released', order_id)
                    return self.response('released')
                return self.response('ignored')
            if session.get('payment_status') == 'unpaid':
                audit('webhook_unpaid', order_id)
                return self.response('pending')
            charge, created, amount = capture_fields(session, identifier, order, environment)
            PaymentJournal.record(provider='stripe', environment=environment, account='primary',
                                  kind='capture', reference=charge, evidence=identifier, amount=amount,
                                  order_id=order_id, occurred_at=created)
            completed = await order.complete(local_capture_id(charge), environment=environment)
            if completed:
                audit('webhook_fulfilled', order_id)
            elif order.gdo_val('order_status') == 'needs_review':
                audit('webhook_needs_review', order_id)
            else:
                audit('webhook_already_processed', order_id)
            return self.response('accepted')
        except (InvalidCheckout, KeyError, TypeError):
            audit('webhook_rejected', order_id)
            return self.response('invalid_event', '400 Bad Request')
        except Exception:
            # Recoverable DB/API failures must remain retryable without exposing payloads.
            audit('webhook_retry', order_id)
            return self.response('retry', '503 Service Unavailable')
