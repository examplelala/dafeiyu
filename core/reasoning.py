"""Context and reasoning capability. No local paths, gateway credentials or IO protocols."""


class ContextReasoner:
    def __init__(self, context_provider, gateway):
        self.context_provider, self.gateway = context_provider, gateway

    def generate(self, body, tools=None):
        incoming = body.get('system', '')
        if isinstance(incoming, list):
            incoming = '\n'.join(b.get('text', '') for b in incoming if isinstance(b, dict) and b.get('type') == 'text')
        prepared = dict(body, system=(str(incoming) + '\n\n' + self.context_provider())[-35000:])
        return self.gateway(prepared, tools)
