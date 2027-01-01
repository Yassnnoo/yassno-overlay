"""Private OAuth exchange for Yassno pilots. Local demo or a TLS-fronted WSGI app."""
import json
import os
import re
from urllib import error, parse, request

TOKEN = 'https://oauth2.googleapis.com/token'
SCOPE = 'https://www.googleapis.com/auth/spreadsheets.readonly'


def application_for(client):
    client_id=client['client_id']
    secret=client['client_secret']

    def app(env,respond):
        def reply(status,data):
            body=json.dumps(data).encode()
            respond(status,[('Content-Type','application/json'),('Cache-Control','no-store'),
                            ('Content-Length',str(len(body)))])
            return [body]
        if env['PATH_INFO']!='/v1/pilot' or env['REQUEST_METHOD']!='POST' or env.get('CONTENT_TYPE')!='application/json' or env.get('HTTP_ORIGIN'):
            return reply('403 Forbidden',{})
        try:
            n=int(env.get('CONTENT_LENGTH') or 0)
            if not 0<n<=8192:
                raise ValueError()
            data=json.loads(env['wsgi.input'].read(n))
            if not isinstance(data,dict) or not all(isinstance(v,str) and v for v in data.values()):
                raise ValueError()
            if data=={'action':'config'}:
                return reply('200 OK',{'client_id':client_id})
            if data['client_id']!=client_id:
                raise ValueError()
            grant=data['grant_type']
            if grant=='authorization_code':
                if set(data)!={'client_id','grant_type','code','code_verifier','redirect_uri'}:
                    raise ValueError()
                if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{4,5}/',data['redirect_uri']) or not re.fullmatch(r'[A-Za-z0-9_-]{43,128}',data['code_verifier']):
                    raise ValueError()
            elif grant!='refresh_token' or set(data)!={'client_id','grant_type','refresh_token'}:
                raise ValueError()
        except (ValueError,TypeError,KeyError):
            return reply('400 Bad Request',{})
        try:
            form=parse.urlencode(dict(data,client_secret=secret)).encode()
            with request.urlopen(TOKEN,form,timeout=12) as res:
                result=json.load(res)
        except error.HTTPError as ex:
            if ex.code in (400,401):
                return reply('401 Unauthorized',{})
            return reply('503 Service Unavailable',{})
        except (ValueError,OSError):
            return reply('503 Service Unavailable',{})
        editor=result.get('scope')==SCOPE.removesuffix('.readonly')
        if not editor and result.get('scope','').split()!=[SCOPE]:
            return reply('403 Forbidden',{})
        return reply('200 OK',{k:result[k] for k in ('access_token','refresh_token','expires_in') if k in result} | ({'editor':True} if editor else {}))
    return app


def application(env,respond):
    return application_for(dict(client_id=os.environ['YASSNO_GOOGLE_ID'],
                                client_secret=os.environ['YASSNO_GOOGLE_SECRET']))(env,respond)
