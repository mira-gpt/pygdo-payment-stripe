from urllib.parse import quote

from gdo.base.Method import Method


class stripe(Method):
    @classmethod
    def gdo_trigger(cls) -> str:
        return 'stripe'

    def gdo_execute(self):
        configured = self.gdo_module().get_config_val('stripe_brand_handle')
        handle = (configured or '').strip().removeprefix('@').strip()
        if not handle:
            return self.reply('msg_stripe_brand_handle_missing')
        url = f'https://stripe.com/@{quote(handle, safe="")}'
        return self.reply('msg_stripe_brand_handle', (url,))
