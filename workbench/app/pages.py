"""Static HTML handed to the adapter."""

LOGIN_PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>登录 · 大肥鱼</title><link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/theme.css"><body><main class="login-page"><form method="post" action="/login" class="panel login-form"><div class="brand-icon">◒</div><h1>大肥鱼</h1><p>输入本机生成的访问口令，查看你的提醒与事项。</p><label>访问口令<input type="password" name="password" required autocomplete="current-password" autofocus></label><button class="button primary full">进入管理页</button><p class="hint">{{ERROR}}</p></form></main></body></html>"""


def local_window_destination(window_id):
    """Only a known internal window route can be retained across owner login."""
    import re
    if isinstance(window_id,str) and re.fullmatch(r'[a-f0-9]{32}',window_id):
        return '/?view=local-windows&window='+window_id
    return '/'


def login_destination(window_id='', location=''):
    if location in ('phone', 'computer', 'auto'):
        return '/location-update' + ('?device=' + location if location != 'auto' else '')
    return local_window_destination(window_id)


def login_page(error='',window_id='',location=''):
    body=LOGIN_PAGE.replace('{{ERROR}}',error)
    if location in ('phone', 'computer', 'auto'):
        body=body.replace('<div class="brand-icon">','<input type="hidden" name="location" value="'+location+'"><div class="brand-icon">',1)
    if local_window_destination(window_id)!='/':
        body=body.replace('<div class="brand-icon">','<input type="hidden" name="window" value="'+window_id+'"><div class="brand-icon">',1)
    return body
