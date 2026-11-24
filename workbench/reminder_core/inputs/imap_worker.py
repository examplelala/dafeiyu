"""Read-only IMAP worker; JSON input on stdin, credentials never in argv/output."""
import datetime as dt
import email
from email import policy
from email.utils import parsedate_to_datetime
import imaplib
import json
from pathlib import Path
import re
import ssl
import sys
import time


def read_mail(config):
    deadline=time.monotonic()+min(120,float(config.get('timeout_seconds',45)))
    username, password = config.get('username'), config.get('password')
    if config.get('credential_provider') == 'netease-existing':
        filename = 'secondary.json' if config.get('account') == 'secondary' else 'config.json'
        saved = json.loads((Path.home()/'.config/netease-mail'/filename).read_text(encoding='utf-8'))
        username, password = saved.get('email'), saved.get('auth_code')
    if not username or not password:
        raise ValueError('邮箱需要重新连接并填写账号授权码')
    client = imaplib.IMAP4_SSL(config['host'], int(config.get('port',993)), timeout=25,ssl_context=ssl.create_default_context())
    try:
        client.login(username,password)
        if config.get('host') == 'imap.163.com':
            imaplib.Commands.setdefault('ID', ('AUTH','SELECTED'))
            try: client._simple_command('ID','("name" "dafeiyu" "version" "1")')
            except imaplib.IMAP4.error: pass
        mailbox = config.get('mailbox') or 'INBOX'
        status,_ = client.select('"' + mailbox.replace('\\','\\\\').replace('"','\\"') + '"',readonly=True)
        if status != 'OK': raise ValueError('邮件文件夹不可访问')
        validity = client.response('UIDVALIDITY')[1]
        validity = str(validity[0].decode() if validity and validity[0] else 'unknown')
        start = dt.datetime.fromisoformat(config['since'])
        end = dt.datetime.fromisoformat(config['until'])
        # IMAP day bounds are deliberately wider; INTERNALDATE is checked exactly below.
        start_day = (start-dt.timedelta(days=1)).strftime('%d-%b-%Y')
        status,data = client.uid('search',None,'SINCE',start_day)
        if status != 'OK': raise ValueError('邮件查询失败')
        uids = data[0].split() if data and data[0] else []
        limit = min(int(config.get('limit',100)),300)
        chosen = list(reversed(uids[-limit:]))
        mails=[]
        for uid in chosen:
            remaining=deadline-time.monotonic()
            if remaining<=1: raise TimeoutError('邮件读取达到本次时间上限')
            if client.sock: client.sock.settimeout(min(25,remaining))
            status,parts = client.uid('fetch',uid,'(BODY.PEEK[]<0.524288> INTERNALDATE RFC822.SIZE)')
            if status != 'OK': raise ValueError('邮件分页读取失败')
            part = next((p for p in parts if isinstance(p,tuple)),None)
            if part is None: raise ValueError('邮件正文缺失')
            match = re.search(rb'INTERNALDATE "([^"]+)"',part[0])
            at = dt.datetime.strptime(match[1].decode(),'%d-%b-%Y %H:%M:%S %z') if match else None
            message = email.message_from_bytes(part[1],policy=policy.default)
            if at and at.tzinfo and not start <= at <= end: continue
            body=[]
            for item in message.walk():
                if item.get_content_type() == 'text/plain' and item.get_content_disposition() != 'attachment':
                    try: body.append(str(item.get_content()))
                    except (LookupError,UnicodeError): pass
            if not body:
                for item in message.walk():
                    if item.get_content_type() == 'text/html' and item.get_content_disposition() != 'attachment':
                        try: body.append(re.sub('<[^>]+>',' ',str(item.get_content())))
                        except (LookupError,UnicodeError): pass
            text='\n'.join(body)
            mails.append({'id':':'.join([str(username).casefold(),mailbox,validity,uid.decode()]),
                'uid':uid.decode(),'subject':str(message.get('Subject','')),'from':str(message.get('From','')),
                'at':at.isoformat() if at and at.tzinfo else None,'body':text[:12000],
                'truncated':len(text)>12000 or bool(re.search(rb'RFC822.SIZE (\d+)',part[0]) and int(re.search(rb'RFC822.SIZE (\d+)',part[0])[1])>len(part[1]))})
        return {'emails':mails,'complete':len(uids)<=limit,'uidvalidity':validity}
    finally:
        try:
            if client.sock: client.sock.settimeout(1)
            client.logout()
        except Exception: pass


if __name__ == '__main__':
    try:
        print(json.dumps({'ok':True,'data':read_mail(json.load(sys.stdin))},ensure_ascii=False))
    except Exception:
        print(json.dumps({'ok':False,'error':'邮箱读取失败，请核对账号授权、服务器、邮件文件夹和网络；不能据此判断没有邮件。'},ensure_ascii=False))
        sys.exit(1)
