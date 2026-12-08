from gdo.base.Method import Method
from gdo.core.GDT_String import GDT_String
from gdo.payment.GDO_Order import GDO_Order


class result(Method):
    """The browser return only reports current local status; it never charges."""

    def gdo_method_hidden(self):
        return True

    def gdo_connectors(self):
        return 'web'

    def gdo_needs_authentication(self):
        return True

    def gdo_parameters(self):
        return [GDT_String('order').maxlen(48).not_null()]

    def gdo_execute(self):
        try:
            order = GDO_Order.for_user(self.param_val('order'), self._env_user)
        except ValueError:
            return self.err('err_payment_order')
        if order.gdo_val('order_processor') != 'payment_stripe':
            return self.err('err_payment_order')
        status = order.gdo_val('order_status')
        if status == 'paid':
            return self.msg('msg_payment_complete')
        if status == 'needs_review':
            return self.err('err_payment_needs_review')
        if status == 'cancelled':
            return self.err('err_stripe_session_closed')
        return self.msg('msg_stripe_pending')
