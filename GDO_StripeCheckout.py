from gdo.base.GDO import GDO
from gdo.core.GDT_Object import GDT_Object
from gdo.core.GDT_String import GDT_String
from gdo.payment.GDO_Order import GDO_Order


class GDO_StripeCheckout(GDO):
    """Keep Stripe's opaque Session ID separate from legacy order ID limits."""

    def gdo_cached(self):
        return False

    def gdo_columns(self):
        return [
            GDT_Object('stripe_order').table(GDO_Order.table()).primary().cascade_delete(),
            GDT_String('stripe_session').ascii().case_s().maxlen(160).not_null().unique(),
        ]
