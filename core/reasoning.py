"""Context and reasoning capability. No local paths, gateway credentials or IO protocols."""


def compose_system(incoming, context, max_chars=35000):
    """Reserve space for the owning agent's rules before optional client context."""
    if isinstance(incoming,list):
        incoming = '\n'.join(b.get('text','') for b in incoming if isinstance(b,dict) and b.get('type')=='text')
    context = str(context)
    marker = '\n[上下文过长，部分背景未纳入。]'
    if len(context)>max_chars:
        return context[:max_chars-len(marker)]+marker
    available = max_chars-len(context)-(2 if context else 0)
    if available<=0:
        return context
    incoming = str(incoming)
    if len(incoming)>available:
        incoming = incoming[:max(0,available-len(marker))]+marker[:available]
    return incoming+'\n\n'+context if incoming and context else incoming or context


class ContextReasoner:
    def __init__(self, context_provider, gateway, max_chars=35000):
        self.context_provider, self.gateway = context_provider, gateway
        self.max_chars = max_chars

    def generate(self, body, tools=None):
        prepared = dict(body, system=compose_system(body.get('system',''),self.context_provider(),
                                                    max_chars=self.max_chars))
        return self.gateway(prepared, tools)
