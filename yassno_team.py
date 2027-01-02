"""Private Google Sheets bridge for Endurance. No Google SDK required."""
import base64
import ctypes
import hashlib
import json
import os
import secrets
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib import parse, request, error

import yassno_endurance as e

TABS = ['Расписание', 'Гонка LIVE', 'Пит-стопы', 'Пилоты', 'Стратегия']
SHEETS = 'https://sheets.googleapis.com/v4/spreadsheets'
TOKEN = 'https://oauth2.googleapis.com/token'
PRIVATE = Path(os.getenv('LOCALAPPDATA', str(Path.home()))) / 'Yassno' / 'Team'
LOCK = threading.RLock()
services = {}


class Issue(Exception):
    pass


class LoginRequired(Issue):
    pass


def protect(data, decrypt=False):
    """Windows DPAPI, current user only."""
    from ctypes import wintypes as w
    class Blob(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('data', ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    dest = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise Issue('Не удалось открыть ключ Windows. Подключи JSON заново.')
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.data))


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def login(client, cancel, readonly=False):
    verifier = secrets.token_urlsafe(56)
    state = secrets.token_urlsafe(32)
    result = {}
    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = parse.urlsplit(self.path)
            q = parse.parse_qs(url.query)
            if url.path != '/' or q.get('state') != [state]:
                self.send_error(400)
                return
            result['code'] = q.get('code', [''])[0]
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.end_headers()
            self.wfile.write('Можно закрыть вкладку и вернуться в Yassno.'.encode())

    with HTTPServer(('127.0.0.1', 0), Callback) as server:
        server.timeout = .5
        redirect = f'http://127.0.0.1:{server.server_port}/'
        params = dict(client_id=client['client_id'], redirect_uri=redirect, state=state,
                      response_type='code', scope='https://www.googleapis.com/auth/'+('spreadsheets' if readonly=='edit' else 'spreadsheets.readonly' if readonly else 'drive.file'),
                      code_challenge_method='S256', code_challenge=b64(hashlib.sha256(verifier.encode()).digest()),
                      access_type='offline', prompt='consent')
        webbrowser.open('https://accounts.google.com/o/oauth2/v2/auth?' + parse.urlencode(params))
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline and not cancel.is_set():
            server.handle_request()
    if not result.get('code') or cancel.is_set():
        raise Issue('Вход отменён или время истекло.')
    return token(dict(client, code=result['code'], code_verifier=verifier, redirect_uri=redirect,
                      grant_type='authorization_code'))


# Trusted Worker. The local WSGI adapter is only used in isolated tests.
# Never accept a token endpoint, OAuth client or redirect URL from an invitation.
PILOT_SERVICE = 'https://yassno-endurance-login.yassno-overlay.workers.dev/v1/pilot'


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def pilot_exchange(data):
    raw=json.dumps(data).encode()
    if PILOT_SERVICE:
        url=parse.urlsplit(PILOT_SERVICE)
        if url.scheme!='https' or not url.hostname or url.username or url.query or url.fragment:
            raise Issue('Неверный адрес службы входа.')
        req=request.Request(PILOT_SERVICE,raw,{'Content-Type':'application/json','User-Agent':'YassnoOverlay/5.0 (Windows; Endurance)'})
        try:
            with request.build_opener(NoRedirect).open(req,timeout=18) as res:
                return json.load(res)
        except error.HTTPError as ex:
            if ex.headers.get('Content-Type','').split(';')[0]!='application/json':
                raise Issue('Служба входа Cloudflare недоступна. Повтори попытку позже.')
            code=ex.code
        except (OSError,ValueError):
            raise Issue('Служба входа временно недоступна.')
    else:
        # Run the same service locally, without exposing a network listener.
        from io import BytesIO
        import yassno_pilot_service
        config=saved_client()
        if not config:
            raise Issue('В этой локальной сборке не подключена служба входа команды.')
        env=dict(PATH_INFO='/v1/pilot',REQUEST_METHOD='POST',CONTENT_TYPE='application/json',
                 CONTENT_LENGTH=str(len(raw)))
        env['wsgi.input']=BytesIO(raw)
        statuses=[]
        result=yassno_pilot_service.application_for(config)(env,lambda status,headers:statuses.append(status))
        code=int(statuses[0].split()[0])
        if code==200:
            return json.loads(result[0])
    if code==429:
        raise Issue('Слишком много попыток. Повтори вход через минуту.')
    if code==401:
        raise LoginRequired('Сессия истекла. Повтори вход через Google.')
    if code==403:
        raise Issue('Для подключения разреши чтение таблиц в Google.')
    raise Issue('Служба входа временно недоступна.')


def pilot_client():
    identity=pilot_exchange({'action':'config'})['client_id']
    if not identity.endswith('.apps.googleusercontent.com'):
        raise Issue('Некорректная конфигурация входа.')
    return {'client_id':identity,'pilot_service':True}


def token(form):
    if form.pop('pilot_service',False):
        if 'client_secret' in form:
            raise Issue('Некорректная настройка входа.')
        return pilot_exchange(form)
    try:
        with request.urlopen(TOKEN, parse.urlencode(form).encode(), timeout=12) as res:
            return json.load(res)
    except error.HTTPError as ex:
        if ex.code in (400, 401):
            raise LoginRequired('Сессия истекла. Повтори вход через Google.')
        raise


def client_file(path):
    try:
        data = json.loads(Path(path).read_text('utf-8-sig'))['installed']
        client = {k: data[k] for k in ('client_id', 'client_secret')}
        if all(isinstance(s, str) and s for s in client.values()) and client['client_id'].endswith('.apps.googleusercontent.com'):
            return client
    except (ValueError, KeyError, TypeError, OSError):
        pass
    raise Issue('Нужен JSON OAuth-клиента Google типа Desktop app.')


class Google:
    def __init__(self, path, stop):
        self.path, self.stop = path, stop
        self.snapshot = None
        self.expires = 0
        self.editor = False

    def authorize(self, path, readonly=False):
        client = client_file(path) if not isinstance(path,dict) else path
        keys = login(client, self.stop, readonly)
        if readonly=='edit' and not keys.get('editor'):
            raise Issue('Google не разрешил запись. Просмотр остаётся доступен.')
        if not keys.get('refresh_token'):
            raise Issue('Нет доступа для фоновой работы. Повтори вход.')
        with LOCK:
            if self.stop.is_set():
                raise Issue("Остановлено")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_bytes(protect(json.dumps(dict(client, refresh_token=keys['refresh_token'])).encode()))
            tmp.replace(self.path)
        self.snapshot=None
        self.editor=bool(keys.get('editor'))
        self.access=keys['access_token']
        self.expires=time.monotonic()+keys.get('expires_in',3600)-60

    def call(self, suffix='', body=None):
        if self.stop.is_set():
            raise Issue('Остановлено')
        if not self.path.is_file():
            raise LoginRequired('Войди через Google.')
        if time.monotonic() >= self.expires:
            keys = json.loads(protect(self.path.read_bytes(), True))
            response = token(dict(keys, grant_type='refresh_token'))
            self.editor=bool(response.get('editor'))
            self.access = response['access_token']
            self.expires = time.monotonic() + response['expires_in'] - 60
        req = request.Request(SHEETS + suffix, None if body is None else json.dumps(body, ensure_ascii=False).encode(),
                              {'Authorization': 'Bearer ' + self.access, 'Content-Type': 'application/json'})
        try:
            with request.urlopen(req, timeout=16) as res:
                return json.load(res)
        except error.HTTPError as ex:
            if ex.code == 401:
                self.expires = 0
                raise LoginRequired('Повтори вход через Google.')
            if ex.code==403 and body is not None and self.path.name=='guest.bin':
                raise Issue('Google запретил запись. Проверь аккаунт, роль «Редактор» и защиту ячеек H–J.')
            if ex.code in (400, 403, 404):
                raise Issue({400:'Проверь названия и структуру вкладок.',403:'Нет доступа. Проверь аккаунт и Google Sheets API.',
                             404:'Таблица не найдена. Проверь аккаунт Google.'}[ex.code])
            raise




GAMES = ('iracing','lmu','rf2')


def parse_invite(url):
    import re
    match=re.fullmatch(r'(?i:yassno://endurance)/join/(iracing|lmu|rf2)/([A-Za-z0-9_-]{20,128})/?',url)
    if not match:
        raise Issue('Некорректная ссылка Yassno.')
    return match.groups()


def invite_url(game,sid):
    url=f'yassno://endurance/join/{game}/{sid}'
    parse_invite(url)
    return url


def register_protocol(launcher):
    """Only this user's URL scheme. Never pass an invitation through cmd.exe."""
    import sys, winreg
    exe=Path(sys.executable).with_name('pythonw.exe')
    if not exe.exists():
        exe=Path(sys.executable)
    command=f'"{exe}" "{Path(launcher).resolve()}" --invite "%1"'
    name=r'Software\Classes\yassno'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,name) as key:
        try:
            if winreg.QueryValue(key,'') not in ('','URL:Yassno Endurance'):
                return False
        except FileNotFoundError:
            pass
        winreg.SetValueEx(key,'',0,winreg.REG_SZ,'URL:Yassno Endurance')
        winreg.SetValueEx(key,'URL Protocol',0,winreg.REG_SZ,'')
        with winreg.CreateKey(key,r'shell\open\command') as cmd:
            winreg.SetValueEx(cmd,'',0,winreg.REG_SZ,command)
    return True


class Invitations:
    """One local receiver, with atomic handoff for a second launch via URI."""
    def __init__(self,folder):
        import msvcrt
        folder.mkdir(parents=True,exist_ok=True)
        self.file=folder/'invite.txt'
        self.handle=(folder/'invite.lock').open('a+b')
        self.handle.seek(0)
        try:
            msvcrt.locking(self.handle.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            self.handle.close()

    def send(self,url):
        parse_invite(url)
        tmp=self.file.with_suffix('.'+secrets.token_hex(8))
        tmp.write_text(url,encoding='ascii')
        tmp.replace(self.file)

    def poll(self,app):
        try:
            if self.file.exists() and not app.root.grab_current() and (not app.intro or app.intro.done):
                claimed=self.file.with_suffix('.reading')
                self.file.replace(claimed)
                try:
                    if time.time()-claimed.stat().st_mtime<120:
                        with claimed.open('r',encoding='ascii') as f:
                            game,sid=parse_invite(f.read(256))
                        show_invite(app,game,sid)
                finally:
                    claimed.unlink(missing_ok=True)
        except (OSError,ValueError,Issue):
            pass
        finally:
            app.root.after(800,self.poll,app)


def show_invite(app,game,sid):
    invite_url(game,sid)
    app.show_from_tray()
    app.selected=game
    app.home_sub=None
    app.show_endurance(invited=True)
    dialog(app.endurance_page,sid)


def saved_client():
    # Reuse the local desktop OAuth configuration, never the owner's refresh token.
    for game in GAMES:
        key=PRIVATE/(game+'.bin')
        if key.is_file():
            try:
                data=json.loads(protect(key.read_bytes(),True))
                return {k:data[k] for k in ('client_id','client_secret')}
            except (OSError,ValueError,KeyError,Issue):
                continue
    return None


def sheet_id(url):
    import re
    try:
        u = parse.urlsplit(url.strip())
    except ValueError:
        raise Issue('Проверь ссылку Google Таблиц.')
    m = re.fullmatch(r'/spreadsheets/(?:u/\d+/)?d/([\w-]{20,128})(?:/(?:edit|view|preview|copy|htmlview)?)?/?',u.path,re.ASCII)
    if u.scheme != 'https' or u.netloc.lower() != 'docs.google.com' or not m:
        raise Issue('Вставь ссылку https://docs.google.com/spreadsheets/d/…')
    return m[1]


def decode_schedule(values, game, title=None):
    """Import only the organiser's accepted schedule, never unconfirmed H:J or user formulas."""
    rows, live, pilots, strategy = values
    if live[0][0] != 'Гонка · '+game:
        raise Issue('Другой симулятор или формат. Выбери симулятор этой гонки.')
    if rows[0][:3] != ['Стинт','Пилот','Выезд · местное'] or pilots[0][0]!='Пилот · план':
        raise Issue('Нужна командная таблица из Yassno Endurance.')
    names=[]
    for row in pilots[1:]:
        if not row or row[0]=='Пилот · игра':
            break
        name=row[0]
        if not isinstance(name,str) or not name.strip() or len(name)>64 or not name.isprintable():
            raise ValueError()
        names.append(name)
    if not 1<=len(names)<=12 or len(set(names))!=len(names) or not 1<len(rows)<=2881:
        raise ValueError()
    p=e.default_plan()
    p.update(count=len(names),sync=True)
    p['names'][:len(names)]=names
    if strategy[0][4:5]==['Старт · UTC']:
        start,minutes,block,stint,pit=strategy[1][4:9]
        start=int(datetime.strptime(start,'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp())
        if not 946684800<=start<=4102444800:
            raise ValueError()
        p.update(start=start, minutes=e.bounded(minutes,1,2880,'Гонка'),
                 block=e.bounded(block,1,24,'Блок'), stint=e.bounded(stint,1,720,'Стинт'),
                 pit=e.bounded(pit,0,3600,'Пит'))
    else:
        # Legacy sheets report local dates without year. Use the original title to resolve New Year.
        anchor=datetime.strptime(title.split(' · ')[-1],'%d.%m.%Y %H:%M')
        def nearest(value,ref):
            candidates=[]
            for year in range(ref.year-1,ref.year+2):
                try:
                    candidates.append(datetime.strptime(str(year)+' '+value,'%Y %d.%m %H:%M:%S'))
                except ValueError:
                    pass
            return min(candidates,key=lambda x:abs(x-ref))
        begin=nearest(rows[1][2],anchor)
        end=nearest(strategy[1][1],begin)
        p.update(start=int(begin.timestamp()),minutes=e.bounded(round((end-begin).total_seconds()/60),1,2880,'Гонка'),
                 block=next((i for i,r in enumerate(rows[1:25]) if r[1]!=rows[1][1]),1),
                 stint=e.bounded(rows[1][4],1,720,'Стинт'),pit=e.bounded(rows[1][5],0,3600,'Пит'))
    for i,r in enumerate(rows[1:]):
        if not any(r[:7]) and title is None and i>0:
            continue
        if r[0]!=i+1:
            raise ValueError()
        p['edits'][str(i)]=dict(pilot=names.index(r[1]),stint=e.bounded(r[4],1,720,'Стинт'),
                                pit=e.bounded(r[5],0,3600,'Пит'))
    e.schedule(p)
    return p


CREW='Экипаж'
CREW_HEADER=['UTC','Кто','Событие','Изменения']


STAT_HEADERS=e.PIT_COLUMNS[1:]


def schedule_style(sheets):
    """Format the schedule without touching data, validations or access rights."""
    by_title={s['properties']['title']:s for s in sheets}
    requests=[]
    def rgb(color):
        return dict(zip(('red','green','blue'),[int(color[i:i+2],16)/255 for i in (1,3,5)]))
    def fmt(bg,fg,bold=False):
        return dict(backgroundColor=rgb(bg),textFormat=dict(foregroundColor=rgb(fg),bold=bold))
    for title,first,widths,driver in [
        (TABS[0],0,[72,205,158,158,112,118,155,205,106,108,335,168,120,125,94],1),
        (TABS[3],0,[210,230,110,142],0),
        (CREW,5,[72,205,160,160,90,90,155],6)]:
        tab=by_title.get(title)
        if not tab:
            continue
        props=tab['properties']
        sheet=props['sheetId']
        end=first+len(widths)
        marker='YassnoSchedule1'
        if any(marker in str(rule) for rule in tab.get('conditionalFormats',[])):
            continue
        def area(a,b,row=1,stop=None):
            target=dict(sheetId=sheet,startColumnIndex=a,endColumnIndex=b,startRowIndex=row)
            if stop is not None:
                target['endRowIndex']=stop
            return target
        def paint(target,style):
            requests.append(dict(repeatCell=dict(range=target,cell=dict(userEnteredFormat=style),
                fields=','.join('userEnteredFormat.'+key for key in style))))
        def rule(target,expression,style):
            condition=dict(type='CUSTOM_FORMULA',values=[dict(userEnteredValue=expression)])
            requests.append(dict(addConditionalFormatRule=dict(index=0,
                rule=dict(ranges=[target],booleanRule=dict(condition=condition,format=style)))))
        def size(axis,a,b,px):
            requests.append(dict(updateDimensionProperties=dict(
                range=dict(sheetId=sheet,dimension=axis,startIndex=a,endIndex=b),
                properties=dict(pixelSize=px),fields='pixelSize')))
        if title==TABS[0]:
            requests.append(dict(updateSheetProperties=dict(properties=dict(sheetId=sheet,
                gridProperties=dict(frozenColumnCount=2,hideGridlines=True)),
                fields='gridProperties.frozenColumnCount,gridProperties.hideGridlines')))
        size('ROWS',0,1,39)
        size('ROWS',1,min(2881,props['gridProperties']['rowCount']),31)
        for col,w in enumerate(widths,first):
            size('COLUMNS',col,col+1,w)
        paint(area(first,end,0,1),dict(fmt('#152D40','#F2FAFF',True),verticalAlignment='MIDDLE',horizontalAlignment='CENTER'))
        paint(area(first,end),dict(fmt('#FFFFFF','#243B50'),verticalAlignment='MIDDLE'))
        if title==TABS[0]:
            paint(area(7,10,0,1),dict(fmt('#106653','#FFFFFF',True),horizontalAlignment='CENTER'))
            paint(area(7,10),fmt('#E2F6EC','#135B47'))
            paint(area(10,15,0,1),fmt('#304B68','#F2FAFF',True))
            paint(area(2,7),dict(horizontalAlignment='CENTER'))
            paint(area(8,15),dict(horizontalAlignment='CENTER'))
        if title!=TABS[3]:
            paint(area(first,first+1),dict(horizontalAlignment='CENTER'))
        col=chr(65+driver)
        stripe=area(first,7 if title==TABS[0] else end)
        rule(stripe,f'=ISEVEN(ROW())*(${col}2<>"")+N("{marker}")=1',fmt('#F0F5FA','#243B50'))
        if title!=TABS[3]:
            status=first+6
            for value,bg,fg in [('На трассе','#C7F5D7','#116038'),('На пит-лейне','#FFE6BD','#844508'),
                                ('Готовиться','#FFF0AA','#735108'),('Завершён','#E3E9F0','#56677D')]:
                rule(area(status,status+1),f'=${chr(65+status)}2="{value}"',fmt(bg,fg,True))
        else:
            rule(area(0,4),'=$A2="Пилот · игра"',fmt('#304B68','#FFFFFF',True))
        for i,color in enumerate(e.COLORS):
            # Match the roster by position so renaming and swapping drivers need no format writes.
            ref=f"""INDIRECT("'Пилоты'!A{i+2}")""" if title!=TABS[3] else f'$A${i+2}'
            expr=f'=(${col}2<>"")*(${col}2={ref})*(${col}2<>"Пилот · игра")*(${col}2<>"* По записи")=1'
            ink='#'+''.join(f'{int(int(color[j:j+2],16)*.36):02x}' for j in (1,3,5))
            rule(area(driver,driver+1),expr,fmt(color,ink,True))
    return requests


def race_cover(sheets,game,sid):
    """Add a linked overview without shifting any cells used by older launchers."""
    tabs={s['properties']['title']:s['properties']['sheetId'] for s in sheets}
    title='Обзор гонки'
    if title in tabs or not set(TABS).issubset(tabs):
        return []
    sheet=secrets.randbelow(1000000000)+100
    while sheet in tabs.values():
        sheet+=1
    def rgb(color):
        return {key:int(color[i:i+2],16)/255 for key,i in zip(('red','green','blue'),(1,3,5))}
    lime='#D5F572'
    navy='#0C1C30'
    blue='#173653'
    white='#FFFFFF'
    props=dict(title=title,sheetId=sheet,index=0,tabColorStyle=dict(rgbColor=rgb(lime)),
               gridProperties=dict(rowCount=2885,columnCount=8,frozenRowCount=5,hideGridlines=True))
    req=[dict(addSheet=dict(properties=props))]
    def area(r,b,c,d):
        return dict(sheetId=sheet,startRowIndex=r,endRowIndex=b,startColumnIndex=c,endColumnIndex=d)
    def size(axis,a,b,px):
        req.append(dict(updateDimensionProperties=dict(range=dict(sheetId=sheet,dimension=axis,
            startIndex=a,endIndex=b),properties=dict(pixelSize=px),fields='pixelSize')))
    def style(bg,fg,bold):
        return dict(backgroundColor=rgb(bg),textFormat=dict(foregroundColor=rgb(fg),bold=bold))
    def block(row,a,b,value,bg,fg,points,number=None,link=None):
        target=area(row,row+1,a,b)
        fmt=style(bg,fg,True)
        fmt.update(verticalAlignment='MIDDLE',horizontalAlignment='CENTER')
        fmt['textFormat'].update(fontSize=points,fontFamily='Roboto')
        if link:
            fmt['textFormat']['link']=dict(uri='https://docs.google.com/spreadsheets/d/'+sid+'/edit#gid='+str(tabs[link]))
        if number:
            fmt['numberFormat']=dict(type='TIME',pattern=number)
        val={'formulaValue' if value.startswith('=') else 'stringValue':value}
        req.append(dict(repeatCell=dict(range=area(row,row+1,a,a+1),
            cell=dict(userEnteredValue=val,userEnteredFormat=fmt),fields='userEnteredValue,userEnteredFormat')))
        if b>a+1:
            req.append(dict(mergeCells=dict(range=target,mergeType='MERGE_ALL')))
    for i,w in enumerate((76,234,159,159,94,105,182,156)):
        size('COLUMNS',i,i+1,w)
    for i,h in enumerate((38,64,28,44,36)):
        size('ROWS',i,i+1,h)
    size('ROWS',5,2885,32)
    sim={'iracing':'iRacing','lmu':'Le Mans Ultimate','rf2':'rFactor 2'}[game]
    block(0,0,2,'YASSNO    /    ENDURANCE',lime,navy,12)
    block(0,2,6,"='Гонка LIVE'!B1",blue,'#9ADFFF',12)
    block(0,6,8,'Изменить расписание  ↗',blue,lime,11,link=TABS[0])
    block(1,0,2,sim,navy,white,20)
    block(1,2,6,"='Расписание'!C2&\"   →   \"&'Стратегия'!B2",navy,white,18)
    block(1,6,8,"='Стратегия'!F2/1440",navy,lime,23,'[h]" ч "mm" мин"')
    for j,(label,formula) in enumerate([
        ('НА СТАРТЕ',"='Расписание'!B2"),
        ('СТИНТОВ',"=COUNT('Расписание'!A2:A2881)"),
        ('ПИТОВ ВПЕРЕДИ',"='Стратегия'!B3"),
        ('ПИЛОТОВ В ПЛАНЕ',"=COUNTUNIQUE('Расписание'!B2:B2881)")]):
        bg=blue if j%2==0 else '#1D405B'
        block(2,j*2,j*2+2,label,bg,'#B6D7EE',9)
        block(3,j*2,j*2+2,formula,bg,white,15)
    for i,name in enumerate(('СТИНТ','ПИЛОТ','ВЫЕЗД','КОНЕЦ','МИН','ПИТ, С','СТАТУС','ПОГОДА')):
        block(4,i,i+1,name,navy,'#BCEAFF',10)
    body=area(5,2885,0,8)
    req.append(dict(repeatCell=dict(range=body,cell=dict(userEnteredFormat=dict(style(white,blue,False),
        verticalAlignment='MIDDLE',horizontalAlignment='CENTER')),fields='userEnteredFormat')))
    for col,src in [(0,'A2:G2881'),(7,'L2:L2881')]:
        formula=f"""=ARRAYFORMULA('Расписание'!{src}&"")"""
        req.append(dict(repeatCell=dict(range=area(5,6,col,col+1),cell=dict(userEnteredValue=dict(formulaValue=formula)),
            fields='userEnteredValue.formulaValue')))
    def rule(target,expr,fmt):
        cond=dict(type='CUSTOM_FORMULA',values=[dict(userEnteredValue=expr)])
        req.append(dict(addConditionalFormatRule=dict(index=0,rule=dict(ranges=[target],
            booleanRule=dict(condition=cond,format=fmt)))))
    rule(body,'=ISODD(ROW())*($A6<>"")=1',style('#EFF5FA',blue,False))
    for i,color in enumerate(e.COLORS):
        rule(area(5,2885,1,2),f"""=($B6<>"")*($B6=INDIRECT("'Пилоты'!A{i+2}"))=1""",style(color,navy,True))
    for value,bg in [('На трассе',lime),('Готовиться','#FFE38A'),('На пит-лейне','#FFBF92')]:
        rule(area(5,2885,6,7),f'=$G6="{value}"',style(bg,navy,True))
    req.append(dict(addProtectedRange=dict(protectedRange=dict(range=dict(sheetId=sheet),
        description='Обзор обновляется из расписания',warningOnly=True))))
    return req


def ensure_stats(api,sid,game=None):
    """Owner installs protected relative references once. Editors publish to the crew tab."""
    if getattr(api,'stats_id',None)==sid:
        return
    url='/'+sid
    props=api.call(url+'?fields=sheets(properties(sheetId,title,gridProperties(columnCount,rowCount)),conditionalFormats(booleanRule(condition(values))))')['sheets']
    tabs={s['properties']['title']:s['properties'] for s in props}
    requests=[]
    linked=0
    for name,start,area in [(TABS[0],10,'K1:O2881'),(CREW,21,'V1:Z2881')]:
        tab=tabs[name]
        grid=tab['gridProperties']
        width=grid['columnCount']
        sheet=tab['sheetId']
        if width<start or grid['rowCount']<2881:
            raise Issue(f'Проверь размер вкладки «{name}».')
        if width>start:
            if width<start+5:
                raise Issue(f'Часть колонок занята · {name}.')
            existing=api.call(url+'/values/'+parse.quote(f"'{name}'!{area}")+'?valueRenderOption=FORMULA').get('values',[])
            if existing:
                if existing[0]!=STAT_HEADERS:
                    raise Issue(f'Колонки {area} заняты · {name}. Данные сохранены без изменений.')
                if name==TABS[0]:
                    for i,row in enumerate(existing[1:],2):
                        expected=[f"='Экипаж'!{col}{i}" for col in "VWXYZ"]
                        if row!=expected and row!=[v.replace("'","") for v in expected]:
                            raise Issue('В K–O есть ручные правки. Сохрани их перед синхронизацией.')
                    linked=len(existing)-1
                continue
        else:
            requests.append(dict(appendDimension=dict(sheetId=sheet,dimension='COLUMNS',length=5)))
        requests.append(dict(updateCells=dict(start=dict(sheetId=sheet,rowIndex=0,columnIndex=start),
            rows=[dict(values=[dict(userEnteredValue=dict(stringValue=h)) for h in STAT_HEADERS])],
            fields='userEnteredValue')))
        for j,w in enumerate((335,165,120,125,95)):
            requests.append(dict(updateDimensionProperties=dict(
                range=dict(sheetId=sheet,dimension='COLUMNS',startIndex=start+j,endIndex=start+j+1),
                properties=dict(pixelSize=w),fields='pixelSize')))
        requests.append(dict(repeatCell=dict(range=dict(sheetId=sheet,startColumnIndex=start,endColumnIndex=start+5,endRowIndex=1),
            cell=dict(userEnteredFormat=dict(backgroundColor=dict(red=.09,green=.17,blue=.21),
                textFormat=dict(bold=True,foregroundColor=dict(red=.79,green=.94,blue=.46)))),fields='userEnteredFormat')))
    if requests:
        api.call(url+':batchUpdate',dict(requests=requests))
    api.stats_id=sid
    api.stats_rows=linked
    api.style_warning=""
    theme=schedule_style(props)
    if game in GAMES:
        theme.extend(race_cover(props,game,sid))
    if theme:
        try:
            api.call(url+':batchUpdate',dict(requests=theme))
        except (Issue,OSError,ValueError):
            # A formatting failure must not block race sync.
            api.style_warning='Не удалось оформить таблицу. Повтор при следующем запуске.'


def link_stats(api,sid,size):
    if api.stats_rows==size:
        return
    target=dict(sheetId=1,startColumnIndex=10,endColumnIndex=15,startRowIndex=1,endRowIndex=size+1)
    requests=[dict(repeatCell=dict(range=target,cell=dict(userEnteredValue=dict(formulaValue="='Экипаж'!V2")),
                                 fields='userEnteredValue'))]
    if api.stats_rows and api.stats_rows>size:
        requests.append(dict(repeatCell=dict(range=dict(target,startRowIndex=size+1,endRowIndex=api.stats_rows+1),
                        cell={},fields='userEnteredValue')))
    api.call('/'+sid+':batchUpdate',dict(requests=requests))
    api.stats_rows=size


def stats_range(d,size,previous=0):
    stats=e.schedule_stats(d)
    values=[stats.get(i,['—']*5) for i in range(size)]
    values.extend([['']*5]*max(0,previous-size))
    return dict(range="'Экипаж'!V2",values=values)


def crew_sheet(api,sid,create=False):
    """No changes to protections or existing five tabs. Discover old workbooks lazily."""
    if not isinstance(api,Google):
        return False
    if getattr(api,'crew_id',None)==sid:
        return True
    if not create and getattr(api,'retry_sheet',('',0))[0]==sid and api.retry_sheet[1]>time.monotonic():
        return False
    url='/'+sid
    sheets=api.call(url+'?fields=sheets(properties(sheetId,title))')['sheets']
    if any(s['properties']['title']==CREW for s in sheets):
        title=api.call(url+'/values/'+parse.quote("'Экипаж'!A1:D1")).get('values',[])
        if title!=[CREW_HEADER]:
            raise Issue('Вкладка «Экипаж» занята. Проверь заголовок перед синхронизацией.')
    else:
        if not create:
            api.retry_sheet=(sid,time.monotonic()+15)
            return False
        props=dict(title=CREW,gridProperties=dict(rowCount=3000,columnCount=21,frozenRowCount=1))
        new_id=secrets.randbelow(1000000000)+100
        props['sheetId']=new_id
        requests=[dict(addSheet=dict(properties=props))]
        for a,b,width in [(0,3,155),(3,4,375),(5,12,140),(15,21,155),(16,17,350)]:
            requests.append(dict(updateDimensionProperties=dict(range=dict(sheetId=new_id,dimension='COLUMNS',startIndex=a,endIndex=b),
                            properties=dict(pixelSize=width),fields='pixelSize')))
        requests.append(dict(updateDimensionProperties=dict(range=dict(sheetId=new_id,dimension='COLUMNS',startIndex=12,endIndex=15),
                            properties=dict(hiddenByUser=True),fields='hiddenByUser')))
        requests.append(dict(repeatCell=dict(range=dict(sheetId=new_id,endRowIndex=1),
                        cell=dict(userEnteredFormat=dict(backgroundColor=dict(red=.09,green=.16,blue=.20),
                        textFormat=dict(bold=True,foregroundColor=dict(red=.79,green=.94,blue=.46)))),
                        fields='userEnteredFormat')))
        api.call(url+':batchUpdate',dict(requests=requests))
        api.call(url+'/values:batchUpdate',dict(valueInputOption='RAW',data=[
            dict(range="'Экипаж'!A1:D1",values=[CREW_HEADER])]))
    api.crew_id=sid
    return True


def journal(api,sid,author,event,text):
    if not crew_sheet(api,sid,True):
        return
    row=[datetime.now(timezone.utc).strftime('%d.%m %H:%M:%S'),author,event,text]
    api.call('/'+sid+'/values/'+parse.quote("'Экипаж'!A:D")+':append?valueInputOption=RAW',
             dict(values=[row]))


def unpack_live(raw,game,plan):
    if not raw or not raw[0]:
        return {}
    try:
        d=json.loads(raw[0][0])
        if d['game']!=game or abs(d['start']-plan['start'])>3600 or not 1<=d['length']<=172800:
            return {}
        if not 0<=d['elapsed']<=360000 or not 0<=d['missed']<=2880 or d['updated']>time.time()+60:
            return {}
        d['pits']=[json.loads(r[0]) for r in raw[1:1+d['count']]]
        if d.get('report_parts'):
            import yassno_endurance_report as report
            a=1+d['count']
            n=d['report_parts']
            if type(n) is int and 0<n<=160:
                book=report.unpack(raw[a:a+n])
                if book:
                    d['book']=book
        if len(d['pits'])!=d['count']:
            return {}
        last=0
        for pit in d['pits']:
            if not last<=pit['entry']<pit['exit']<=d['elapsed']:
                return {}
            last=pit['exit']
        if not all(type(d[k]) is int for k in ('length','start','elapsed','missed','count')) or not all(
                type(d[k]) is bool for k in ('finished','timed','linked')) or not d['linked']:
            return {}
        if not isinstance(d['key'],list) or len(d['key'])<2 or d['key'][0]!=game or not isinstance(d['updated'],(int,float)):
            return {}
        if d.get('visit'):
            v=d['visit']
            if not isinstance(v['before'].get('driver'),str) or not 0<=v['entry']<=d['elapsed'] or not 0<=v['stopped']<=d['elapsed'] or not isinstance(v['lap'],int):
                return {}
        tables(plan,d,game)
        return d
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,OSError):
        return {}


def combine_live(local,remote,plan=None):
    if not remote:
        return {} if local.get('observer') else local
    if not local or local.get('observer') or local['key'][:2]!=remote['key'][:2] or abs(local['start']-remote['start'])>30:
        return remote
    if remote.get('finished') or local['updated']<=remote['updated'] or local['elapsed']+3<remote['elapsed']:
        return remote
    # A relief driver may have connected after previous stops.
    visits=list(remote['pits'])
    for v in local['pits']:
        if not visits or v['entry']>=visits[-1]['exit'] and v['entry']-visits[-1]['entry']>4:
            visits.append(v)
    merged=dict(local,start=remote['start'],pits=visits,missed=remote['missed'])
    # A handover can split the entry and exit across two computers.
    prior=remote.get('visit')
    if plan and prior and not local.get('visit') and not local.get('lane') and not local.get('garage') and (
            prior.get('stopped',0)>=2 and 3<=local['elapsed']-prior['entry']<=600
            and (not visits or visits[-1]['exit']<prior['entry']) and local.get('sample')
            and local.get('driver') and prior['before'].get('driver')!=local['driver']):
        v=dict(prior,exit=local['elapsed'],after=local['sample'],estimated_exit=True)
        e.classify_stop(plan,merged,v)
        visits.append(v)
    if remote.get('book'):
        import yassno_endurance_report as report
        merged['book']=report.merge(local.get('book'),remote['book'])
    return merged


def approved_edits(raw):
    result={}
    for i,r in enumerate(raw):
        if r and r[0]:
            try:
                v=json.loads(r[0])
                if isinstance(v,list) and len(v)==3:
                    result[str(i)]=v
            except (TypeError,ValueError):
                pass
    return result


def apply_inputs(plan,rows,ack,live,approved):
    """Only valid future cells participate. Ignore values already consumed by the host."""
    locked=e.completed_stints(live)+live.get('missed',0)+int(bool(live))
    size=len(e.adjusted(plan,live))
    if live.get('finished'):
        locked=size
    state={'inputs':approved_edits(ack)}
    remote=[r[7:10] if i<size or str(i) in approved else [] for i,r in enumerate(rows[1:])]
    size=max(size,len(remote))
    for i in range(min(locked,len(remote))):
        allowed=approved.get(str(i),['']*3)
        remote[i]=[x if x==allowed[j] else '' for j,x in enumerate(remote[i])]
    return merge(plan,state,remote,0,size)[0]


def crew_board(plan,d,game):
    start=d.get('start',plan['start'])
    rows=[['Стинт','Пилот','Выезд UTC','Конец UTC','Мин','Пит, с','Статус']]
    def utc(t):
        return datetime.fromtimestamp(start+t,timezone.utc).strftime('%d.%m %H:%M:%S')
    schedule=tables(plan,d,game)[0]
    for i,(_,a,b,c) in enumerate(e.adjusted(plan,d),1):
        rows.append([i,schedule[i][1],utc(a),utc(b),round((b-a)/60,1),c-b,schedule[i][6]])
    return rows


def save_results(team):
    d=team.shared
    if not d.get('finished') or not d.get('book') or not team.current_id or team.stop.is_set():
        return
    sid=team.current_id
    signature=(sid,d['start'],len(d['book']['laps']),len(d['pits']))
    if getattr(team,'reported',None)==signature:
        return
    import yassno_endurance_report as report
    r=report.archive(team.path.parent,d)
    api=team.reader if team.guest else team.api
    if not isinstance(api,Google) or team.guest and (not api.editor or team.prefs.get('share')!=sid):
        team.reported=signature
        return
    url='/'+sid
    sheets=api.call(url+'?fields=sheets(properties(sheetId,title))')['sheets']
    rows=report.sheet_rows(r)
    if any(s['properties']['title']=='Итоги' for s in sheets):
        # Never clear or replace a sheet made by a teammate.
        header=api.call(url+'/values/'+parse.quote("'Итоги'!A1:B1")).get('values',[])
        if header!=[rows[0]]:
            team.reported=signature
            team.alert='Итоги сохранены локально · лист «Итоги» уже занят'
            team.alert_until=time.monotonic()+30
            return
    else:
        sheet=secrets.randbelow(1000000000)+100
        props=dict(title='Итоги',sheetId=sheet,gridProperties=dict(rowCount=max(1000,len(rows)+30),columnCount=10,frozenRowCount=1))
        requests=[dict(addSheet=dict(properties=props))]
        for a,b,width in [(0,1,325),(1,2,245),(2,9,140),(7,8,325)]:
            requests.append(dict(updateDimensionProperties=dict(range=dict(sheetId=sheet,dimension='COLUMNS',startIndex=a,endIndex=b),
                            properties=dict(pixelSize=width),fields='pixelSize')))
        for i,row in enumerate(rows):
            if i==0 or row in (report.DRIVER_COLS,report.STINT_COLS,report.STOP_COLS,['Разбор'],['Номинации'],['Круг','Позиция']):
                requests.append(dict(repeatCell=dict(range=dict(sheetId=sheet,startRowIndex=i,endRowIndex=i+1),
                    cell=dict(userEnteredFormat=dict(backgroundColor=dict(red=.09,green=.17,blue=.21),
                    textFormat=dict(bold=True,foregroundColor=dict(red=.79,green=.94,blue=.46)))),fields='userEnteredFormat')))
        requests.append(dict(updateCells=dict(start=dict(sheetId=sheet,rowIndex=0,columnIndex=0),
            rows=[dict(values=[dict(userEnteredValue=dict(stringValue=v)) for v in rows[0]])],
            fields='userEnteredValue')))
        api.call(url+':batchUpdate',dict(requests=requests))
    api.call(url+'/values:batchUpdate',dict(valueInputOption='RAW',data=[dict(range="'Итоги'!A1",values=rows)]))
    team.reported=signature
    team.alert='Итоги гонки сохранены · отчёт и Google Таблицы'
    team.alert_until=time.monotonic()+30


def publish_board(team,api,sid,p,local,remote,game,author,changed=False):
    d=combine_live(local,remote,p)
    team.shared=d
    source=team.source
    leader=remote.get('source') if remote and time.time()-remote['updated']<24 else None
    active=bool(local and leader in (None,source) and not local.get('observer') and (time.time()-local['updated']<20 or local.get('finished')) and
                (not remote or d is not remote))
    if not changed and not active:
        return
    if not crew_sheet(api,sid,True):
        return
    rows=crew_board(p,d,game)
    prev=getattr(api,'board_size',0)
    data=[dict(range="'Экипаж'!F1",values=rows+[['']*7]*max(0,prev-len(rows)))]
    events=[]
    if active:
        if api is team.reader:
            if getattr(api,'stats_id',None)!=sid and time.monotonic()>=getattr(api,'stats_retry',0):
                api.stats_retry=time.monotonic()+30
                props=api.call('/'+sid+'?fields=sheets(properties(title,gridProperties(columnCount)))')['sheets']
                if any(s['properties']['title']==CREW and s['properties']['gridProperties']['columnCount']>=26 for s in props):
                    header=api.call('/'+sid+'/values/'+parse.quote("'Экипаж'!V1:Z1")).get('values',[])
                    if header==[STAT_HEADERS]:
                        api.stats_id=sid
            if getattr(api,'stats_id',None)==sid:
                data.append(stats_range(d,len(rows)-1,prev-1))
        pits=d['pits']
        doc={k:d[k] for k in ('start','elapsed','updated','length','timed','finished','driver','sample','visit','key','linked') if k in d}
        doc.update(game=game,count=len(pits),missed=d.get('missed',0),source=source)
        doc['key']=[game,str(d['key'][1])[:100]]
        if d.get('visit'):
            doc['visit']={k:v for k,v in d['visit'].items() if k in ('entry','lap','before','stopped','box','incidents')}
        _,live_rows,stop_rows,_,_=tables(p,d,game)
        detail=live_rows+[[],*stop_rows]
        data.append(dict(range="'Экипаж'!P1",values=[(r+['']*6)[:6] for r in detail]+
                         [['']*6]*max(0,getattr(api,'details',0)-len(detail))))
        api.details=len(detail)
        import yassno_endurance_report as report
        parts=report.chunks(d.get('book'))
        doc['report_parts']=len(parts)
        data.append(dict(range="'Экипаж'!M1",values=[[json.dumps(v,ensure_ascii=False)] for v in [doc,*pits]]+[[part] for part in parts]))
        if not remote:
            events.append(('Старт',rows[1][2]+' UTC'))
        for i,v in enumerate(pits[len(remote.get('pits',[])):],len(remote.get('pits',[]))+1):
            events.append((f"Пит {i} · круг {v['lap']}",e.stop_label(v)+f" · {v['stopped']} с"))
        if d['finished'] and not remote.get('finished'):
            events.append(('Финиш',e.clock(d['elapsed'])))
    api.call('/'+sid+'/values:batchUpdate',dict(valueInputOption='RAW',data=data))
    api.board_size=len(rows)
    for event,text in events:
        journal(api,sid,author,event,text)


def editable_row(snapshot,sid,index):
    if not snapshot or snapshot[0]!=sid or not 0<=index<len(snapshot[1][0])-1:
        raise Issue('Расписание обновляется. Повтори через несколько секунд.')
    if snapshot[1][1][0][1:2]==['Финиш']:
        raise Issue('Гонка завершена.')
    row=snapshot[1][0][index+1]
    if len(row)<7 or row[0]!=index+1 or row[6] not in ('План','Готовиться'):
        raise Issue('Можно менять только будущие стинты.')
    return (row[1],row[4],row[5],*(row[7:10]+['']*3)[:3])


def send_stint(api,sid,game,index,base,changes,other=None,author='Пилот',team=None):
    if sheet_id('https://docs.google.com/spreadsheets/d/'+sid)!=sid:
        raise Issue('Проверь ссылку команды.')
    plan=fetch_plan(api,sid,game)
    if not api.editor:
        raise Issue('Требуется разрешение на запись в Google Таблицы.')
    data=[]
    labels=[]
    updates=[(index,base,changes)]+([other] if other else [])
    for i,old,values in updates:
        current=editable_row(api.snapshot,sid,i)
        for j,value in enumerate(values):
            if value==old[j]:
                continue
            if current[j::3]!=old[j::3]:
                raise Issue('Эту ячейку уже изменили. Открой стинт заново.')
            if j==0:
                if value not in plan['names'][:plan['count']]:
                    raise Issue('Изменился состав команды. Открой стинт заново.')
            else:
                value=e.bounded(value,int(j==1),720 if j==1 else 3600,'Стинт')
            if value==current[j+3] and current[j]!=value:
                raise Issue('Это значение уже в таблице. Проверь правки у организатора.')
            data.append(dict(range=f"'Расписание'!{'HIJ'[j]}{i+2}",values=[[value]]))
            labels.append(f"№{i+1} {('пилот','мин','пит')[j]}: {old[j]} → {value}")
    if data:
        if team:
            crew_sheet(api,sid,True)
            for i,old,values in updates:
                accepted=list(getattr(api,'approved',{}).get(str(i),['']*3))
                for j,v in enumerate(values):
                    if v!=old[j]:
                        accepted[j]=v
                data.append(dict(range=f"'Экипаж'!N{i+2}",values=[[json.dumps(accepted,ensure_ascii=False)]]))
        api.call('/'+sid+'/values:batchUpdate',dict(valueInputOption='RAW',data=data))
        if team:
            journal(api,sid,author,'Обмен' if other else 'Правка',', '.join(labels))
            plan=fetch_plan(api,sid,game)
            publish_board(team,api,sid,plan,{},api.remote,game,author,True)

    return plan


def fetch_plan(api, sid, game):
    ranges=["'Расписание'!A1:J2881","'Гонка LIVE'!A1:F48","'Пилоты'!A1:D128","'Стратегия'!A1:I2000","'Пит-стопы'!A1:F2000"]
    shared=crew_sheet(api,sid)
    if shared:
        ranges+=["'Экипаж'!A1:D3000","'Экипаж'!M1:M3000","'Экипаж'!O2:O3000","'Экипаж'!F1:F3000","'Экипаж'!N2:N3000"]
    query=parse.urlencode(dict(ranges=ranges,valueRenderOption='UNFORMATTED_VALUE'),doseq=True)
    try:
        result=api.call('/'+sid+'/values:batchGet?'+query)
        values=[x.get('values',[]) for x in result['valueRanges']]
        title=None
        if values[3][0][4:5]!=['Старт · UTC']:
            title=api.call('/'+sid+'?fields=properties(title)')['properties']['title']
        plan=decode_schedule(values[:4],game,title)
        if len(values)>=5 and all(values[:5]):
            api.snapshot=(sid,[values[i] for i in (0,1,4,2,3)])
            if shared:
                api.history=values[5]
                api.remote=unpack_live(values[6],game,plan)
                api.board_size=len(values[8])
                api.approved=approved_edits(values[9])
                plan=apply_inputs(plan,values[0],values[7],api.remote,api.approved)
                display=tables(plan,api.remote,game)
                for i,row in enumerate(display[0]):
                    if i and i<len(values[0]):
                        row.extend(values[0][i][7:10])
                api.snapshot=(sid,display if api.remote else [display[0],*api.snapshot[1][1:]])
            elif isinstance(api,Google):
                api.history=[]
                api.remote={}
        return plan
    except (ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError):
        raise Issue('Проверь формат расписания Yassno и состав пилотов.')

def workbook(title):
    sheets = []
    for i, name in enumerate(TABS):
        grid = dict(rowCount=3000 if i == 0 else 2000, columnCount=15 if i==0 else 10, frozenRowCount=1)
        sheets.append(dict(properties=dict(sheetId=i+1, title=name, gridProperties=grid)))
    return dict(properties=dict(title=title), sheets=sheets)


def formatting(names, first):
    requests = []
    inputs = dict(sheetId=1, startColumnIndex=7, endColumnIndex=10, startRowIndex=1)
    for i in range(1, 6) if first else ():
        fmt = dict(backgroundColor=dict(red=.09, green=.17, blue=.21),
                   textFormat=dict(bold=True, foregroundColor=dict(red=.79, green=.94, blue=.46)))
        requests.append(dict(repeatCell=dict(range=dict(sheetId=i, endRowIndex=1),
                            cell=dict(userEnteredFormat=fmt), fields='userEnteredFormat')))
        requests.append(dict(updateDimensionProperties=dict(range=dict(sheetId=i, dimension='COLUMNS', startIndex=0, endIndex=10),
                        properties=dict(pixelSize=175), fields='pixelSize')))
        if i==3:
            requests.append(dict(updateDimensionProperties=dict(range=dict(sheetId=i,dimension='COLUMNS',startIndex=1,endIndex=2),
                            properties=dict(pixelSize=350),fields='pixelSize')))
        protection = dict(range=dict(sheetId=i), description='Yassno · автоматический расчёт', warningOnly=False)
        if i == 1:
            protection['unprotectedRanges'] = [inputs]
        requests.append(dict(addProtectedRange=dict(protectedRange=protection)))
    if first:
        requests.append(dict(repeatCell=dict(range=inputs, cell=dict(userEnteredFormat=dict(
            backgroundColor=dict(red=.84, green=.96, blue=.81))), fields='userEnteredFormat.backgroundColor')))
    for col, values in enumerate((names, [1,720], [0,3600]), 7):
        condition = dict(type='ONE_OF_LIST' if col == 7 else 'NUMBER_BETWEEN',
                         values=[dict(userEnteredValue=str(x)) for x in values])
        requests.append(dict(setDataValidation=dict(range=dict(inputs,startColumnIndex=col,endColumnIndex=col+1),
                        rule=dict(condition=condition, strict=True, showCustomUi=col==7))))
    return dict(requests=requests)


def settings(p, index):
    override = p['edits'].get(str(index), {})
    pilot = override.get('pilot', index // p['block'] % p['count'])
    return [p['names'][pilot], override.get('stint', p['stint']), override.get('pit', p['pit'])]


def merge(p, state, remote, locked, size, accept=False, approved=None):
    """Green cells are team requests. Never write into those cells, even on reconnect."""
    edits = p['edits'].copy()
    inputs = {}
    names = p['names'][:p['count']]
    for i, row in enumerate(remote):
        if not row:
            continue
        key = str(i)
        old = state.get('inputs', {}).get(key, ['', '', ''])
        local = settings(p, i)
        base = state.get('base', {}).get(key, local)
        current = local.copy()
        incoming = (row + ['', '', ''])[:3]
        if any(x != '' for x in incoming):
            inputs[key] = incoming
        for j, value in enumerate(incoming):
            if value == '' or value == old[j]:
                continue
            if i >= size or (i<locked and (approved or {}).get(key,['']*3)[j]!=value):
                raise Issue(f'Строка {i+2} вне будущих стинтов. Очисти новую правку.')
            if j == 0:
                if value not in names:
                    raise Issue(f'Строка {i+2} · выбери пилота из списка.')
            else:
                value = e.bounded(value, int(j==1), 720 if j==1 else 3600, f'Строка {i+2}')
            if not accept and local[j] not in (base[j], value):
                raise Issue(f'Конфликт · строка {i+2}. Очисти спорное поле или прими правки команды.')
            current[j] = value
        if current != local:
            item = dict(edits.get(key, {}))
            for j, field in enumerate(('pilot','stint','pit')):
                if current[j] != local[j]:
                    item[field] = names.index(current[j]) if j == 0 else current[j]
            edits[key] = item
    return dict(p, edits=edits), inputs

def live_data(path, p):
    d = e.live_read(e.live_file(path.parent, path.stem))
    if not d.get('linked') or not p.get('sync',True) or not (
            p.get('bind') == d.get('start') or abs(d['start'] - p['start']) <= 3600):
        return {}
    return d


def tables(p, d, game):
    rows = e.adjusted(p,d)
    visits = d.get('pits', [])
    index = d.get('missed',0) + e.completed_stints(d)
    elapsed = d.get('elapsed',0)
    snap = d.get('sample',{})
    start = d.get('start',p['start'])
    def date(t):
        return datetime.fromtimestamp(start+t).strftime('%d.%m %H:%M:%S')
    def val(k):
        return snap.get(k) if snap.get(k) is not None else '—'
    state = 'Ожидание гонки'
    if d:
        state = ('Финиш' if d['finished'] else 'Нет свежих данных' if time.time()-d['updated']>7
                 else 'На пит-лейне' if d.get('visit') else 'На трассе')
    schedule = [['Стинт','Пилот','Выезд · местное','Конец','Мин · план','Пит, с · план','Статус',
                 '✎ Сменить пилота','✎ Минут','✎ Пит, сек']]
    times = [0]*p['count']
    for i,(driver,a,b,c) in enumerate(rows):
        status = 'План'
        if d:
            status = ('Нет записи' if i < d.get('missed',0) else 'Завершён' if i<index else
                      state if i==index else 'Готовиться' if i==index+1 and not d['finished'] else 'План')
        schedule.append([i+1, p['names'][driver], date(a), date(b), *settings(p,i)[1:], status])
        times[driver] += b-a
    live = [['Гонка · '+game, state],['Обновление', date(d['updated']-start) if d else '—'],
            ['До финиша',e.clock(d['length']-elapsed) if d else '—'], ['Пилот',d.get('driver') or '—'],
            ['Позиция', val('rank')], ['Кругов', val('laps')], ['Последний круг, с',val('last')],
            ['Топливо, л', val('fuel')],['Энергия, %',val('energy')],['Трасса, °C',val('track')],
            ['Шина','Остаток, %','Расчёт, %','Темп., °C','Бар','Тормоза, °C']]
    for name,w in zip(('ПЛ','ПП','ЗЛ','ЗП'),snap.get('wheels',[])):
        live.append([name]+[w[k] if w.get(k) is not None else '—' for k in ('wear','estimate','temp','pressure','brake')])
    if game == 'iracing':
        live.append(['iRacing','Замеры шин могут относиться к последнему питу.'])
    pits=[e.PIT_COLUMNS]
    stops=visits+([d['visit']] if d.get('visit') else [])
    pits.extend(e.pit_summary(i,v) for i,v in enumerate(stops,1))
    if stops:
        pits.append(['Пит','Круг','Параметр','Въезд','Стоянка','Выезд'])
    # One row per stop, plus full three-phase details of the most recent stop.
    for i,v in enumerate(visits,1):
        pits.append([i,v['lap'],'Время',date(v['entry']),v['stopped'],date(v['exit'])])
        for row in e.pit_details(v):
            if i==len(visits) or row[0] in ('Топливо','План'):
                pits.append([i,v['lap'],*row])
    pilots = [['Пилот · план','За рулём · план']]
    pilots.extend([p['names'][j],e.clock(t)] for j,t in enumerate(times))
    pilots.append(['Пилот · игра','В движении*','Круги*','Ср. круг, с*'])
    for name,x in d.get('crew',{}).items():
        pilots.append([name,e.clock(x['time']),x['laps'],round(x['total']/x['n'],3) if x['n'] else '—'])
    pilots.append(['* По записи','С момента подключения, время вне пит-лейна'])
    future = rows[index:]
    strategy = [['Стратегия','По расписанию'],['Финиш',date(rows[-1][3])],
                ['Осталось питов',max(0,len(future)-1) if not d.get('finished') else 0],
                ['Стинт','Пилот','Конец стинта','Пит, сек']]
    if not d.get('finished'):
        strategy.extend([j+1,p['names'][k],date(b),c-b] for j,(k,a,b,c) in enumerate(future,index))
    strategy[0].extend(['','', 'Старт · UTC','Минут','Блок','Стинт','Пит, с'])
    strategy[1].extend(['','', datetime.fromtimestamp(start,timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),p['minutes'],p['block'],p['stint'],p['pit']])
    return [schedule, live, pits, pilots, strategy]


def payload(data, previous):
    ranges = []
    for i,(name,rows) in enumerate(zip(TABS,data)):
        width = [7,6,6,4,9][i]
        # Never include team cells H:J after creation.
        if not i:
            ranges.append(dict(range="'Расписание'!H1:J1",values=[rows[0][7:]]))
        values = [r[:width]+['']*max(0,width-len(r)) for r in rows]
        values.extend([['']*width]*max(0,previous.get(name,0)-len(values)))
        ranges.append(dict(range=f"'{name}'!A1",values=values))
    return dict(valueInputOption='RAW',data=ranges)


class Team:
    def __init__(self,path):
        self.path = Path(path)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.api = Google(PRIVATE / (self.path.stem+'.bin'),self.stop)
        self.file = PRIVATE / (self.path.stem+'.json')
        self.state = e.live_read(self.file)
        self.status = 'Таблица не подключена'
        self.busy = False
        self.accept = False
        self.thread = None
        self.schedule_lock=threading.Lock()
        self.guest_path=e.guest_file(self.path)
        self.guest=e.live_read(self.guest_path).get('sheet')
        self.reader=Google(PRIVATE/'guest.bin',self.stop)
        self.joining=False
        self.join_status=''
        self.edit_status=''
        self.pending={}
        self.shared={}
        self.history=[]
        self.alert=''
        self.profile=PRIVATE/(self.path.stem+'-crew.json')
        self.prefs=e.live_read(self.profile)
        self.alias=self.prefs.get('alias') or 'Пилот '+secrets.token_hex(2).upper()
        if not self.prefs.get('alias'):
            self.prefs['alias']=self.alias
            try:
                e.save_plan(self.profile,self.prefs)
            except OSError:
                pass
        self.source=secrets.token_hex(8)
        self.local_notes=[]

    def remember(self,alias,share):
        self.alias=alias.strip()[:24] or self.alias
        self.prefs=dict(alias=self.alias,share=self.current_id if share else '')
        e.save_plan(self.profile,self.prefs)
        self.wake.set()

    def changes(self,rows):
        if self.history and rows and rows[-1]!=self.history[-1] and len(rows[-1])>=4:
            self.alert=' · '.join(map(str,rows[-1][1:4]))[:85]
            self.alert_until=time.monotonic()+14
        self.history=rows

    @property
    def current_id(self):
        return self.guest or self.state.get('id')

    def activate(self,sid,p):
        with LOCK:
            if self.stop.is_set():
                return
            e.save_plan(self.guest_path,dict(p,sheet=sid))
            self.guest=sid
            self.shared={}
            self.history=[]
            self.pending={}
            self.edit_status=''
            self.status=time.strftime('Синхронизировано · %H:%M:%S')
            self.join_status=''
        self.start()

    def submit_stint(self,index,base,changes,other=None):
        sid=self.guest
        result=[]
        self.joining=True
        self.edit_status='Сохранение…' if self.reader.editor else 'Подтверди запись в браузере…'
        def work():
            try:
                if not self.reader.editor:
                    self.reader.authorize(pilot_client(),readonly='edit')
                    with LOCK:
                        for peer in list(services.values()):
                            if peer is not self:
                                peer.reader.editor=False
                                peer.reader.expires=0
                                peer.reader.snapshot=None
                                peer.wake.set()
                if self.stop.is_set() or self.guest!=sid:
                    raise Issue('Команда изменилась. Открой стинт заново.')
                if index is None:
                    self.remember(self.alias,True)
                else:
                    # A poll started before the write must not overwrite its confirmation.
                    with self.schedule_lock:
                        if self.stop.is_set() or self.guest!=sid:
                            raise Issue('Команда изменилась. Открой стинт заново.')
                        plan=send_stint(self.reader,sid,self.path.stem,index,base,changes,other,self.alias,self)
                        pending={index:{j:v for j,v in enumerate(changes) if v!=base[j]}}
                        if other:
                            pending[other[0]]={0:other[2][0]}
                        self.store_guest(sid,plan,pending)
                if index is None:
                    self.edit_status=''
                result.append('')
            except Exception as exc:
                self.edit_status=''
                result.append(str(exc) if isinstance(exc,(Issue,ValueError)) else 'Не удалось подтвердить запись. Проверь связь и расписание.')
            finally:
                self.joining=False
                self.wake.set()
        threading.Thread(target=work,daemon=True).start()
        return result

    def sign_in(self):
        if self.joining:
            return
        self.joining=True
        self.join_status='Заверши вход в браузере…'
        def work():
            try:
                self.reader.authorize(pilot_client(),readonly=True)
                with LOCK:
                    for current in list(services.values()):
                        if current is not self:
                            current.reader.editor=False
                            current.reader.expires=0
                            current.reader.snapshot=None
                        if current.guest:
                            current.wake.set()
                self.join_status='Вход выполнен. Открой приглашение или вставь ссылку.' if not self.guest else 'Вход выполнен. Обновляю данные команды.'
            except Issue as ex:
                self.join_status=str(ex)
            except Exception:
                self.join_status='Не удалось войти. Проверь подключение к Google.'
            finally:
                self.joining=False
        threading.Thread(target=work,daemon=True).start()

    def join(self,sid,client=None,preview=None):
        if self.joining:
            return
        if preview is None and sid==self.state.get('id'):
            raise Issue('Ты организатор этой таблицы. Для неё уже есть подключение.')
        sheet_id('https://docs.google.com/spreadsheets/d/'+sid)
        self.joining=True
        self.join_status='Проверяю доступ к таблице…'
        def work():
            try:
                own=sid==self.state.get('id')
                api=self.api if own else self.reader
                try:
                    if client and not own:
                        raise LoginRequired()
                    p=fetch_plan(api,sid,self.path.stem)
                except LoginRequired:
                    if own:
                        raise
                    self.join_status='Подтверди чтение Google Таблиц в браузере…'
                    self.reader.authorize(pilot_client(),readonly=True)
                    p=fetch_plan(self.reader,sid,self.path.stem)
                if preview is not None:
                    preview.append((sid,p))
                    self.join_status=''
                else:
                    self.activate(sid,p)
            except Issue as ex:
                self.join_status=str(ex)
            except OSError:
                self.join_status='Не удалось подключиться. Проверь интернет и доступ к файлу.'
            except Exception:
                self.join_status='Не удалось прочитать таблицу. Локальный план сохранён.'
            finally:
                self.joining=False
        threading.Thread(target=work,daemon=True).start()

    def leave(self):
        with LOCK:
            self.guest_path.unlink(missing_ok=True)
            self.guest=None
            self.shared={}
            self.history=[]
            self.pending={}
            self.edit_status=''
            self.join_status=''
            self.status='Личный план'
        self.wake.set()

    def follow(self,sid):
        with self.schedule_lock:
            self._follow(sid)

    def _follow(self,sid):
        if sid!=sheet_id('https://docs.google.com/spreadsheets/d/'+sid):
            raise Issue('Проверь ссылку команды.')
        if self.joining:
            return
        p=fetch_plan(self.reader,sid,self.path.stem)
        if isinstance(self.reader,Google) and self.guest==sid and not self.joining:
            self.changes(self.reader.history)
            self.shared=self.reader.remote
            if self.prefs.get('share')==sid and self.reader.editor:
                saved=e.live_read(self.guest_path)
                local=live_data(self.path,dict(p,sync=saved.get('sync',True),bind=saved.get('bind')))
                publish_board(self,self.reader,sid,p,local,self.shared,self.path.stem,self.alias)
        self.store_guest(sid,p)

    def store_guest(self,sid,p,submitted=None):
        with LOCK:
            if self.stop.is_set() or self.guest!=sid:
                return
            old=e.live_read(self.guest_path)
            if submitted is not None:
                self.pending={**self.pending,**submitted}
                self.edit_status=''
            if self.pending and self.reader.snapshot:
                waiting={}
                rows=self.reader.snapshot[1][0]
                for i,fields in self.pending.items():
                    if i+1<len(rows) and all(settings(p,i)[j]==v for j,v in fields.items()):
                        continue
                    if i+1>=len(rows) or rows[i+1][6] not in ('План','Готовиться') or any(
                            (rows[i+1]+['']*3)[7+j]!=v for j,v in fields.items()):
                        self.edit_status=f'Правка стинта {i+1} не применена · проверь план команды'
                    else:
                        waiting[i]=fields
                self.pending=waiting
            if p['start']==old.get('start') and p['minutes']==old.get('minutes'):
                for k in ('sync','bind'):
                    if k in old:
                        p[k]=old[k]
            p['sheet']=sid
            if old!=p:
                e.save_plan(self.guest_path,p)
            self.status=time.strftime('Синхронизировано · %H:%M:%S')



    def start(self, client=None):
        if client:
            self.next_client = client
        if self.thread and self.thread.is_alive():
            self.wake.set()
            return
        self.stop.clear()
        self.thread = threading.Thread(target=self.run,args=(client,),daemon=True)
        self.thread.start()

    def disconnect(self):
        self.stop.set()
        services.pop(self.path,None)
        self.wake.set()
        with LOCK:
            self.file.unlink(missing_ok=True)
            self.api.path.unlink(missing_ok=True)
            self.state = {}
        self.shared={}
        self.local_notes=[]
        self.history=[]
        self.status = 'Связь отключена. Таблица осталась в Google.'

    def save(self, data):
        with LOCK:
            if self.stop.is_set():
                raise Issue('Остановлено')
            e.save_plan(self.file,data)
            self.state = data

    def cycle(self):
        if self.guest:
            return self.follow(self.guest)
        with LOCK:
            if not self.path.exists():
                raise Issue('Сначала сохрани расписание.')
            p = e.read_plan(self.path)
        s = self.state
        game = self.path.stem
        names = p['names'][:p['count']]
        if len(set(names)) != len(names):
            raise Issue('Укажи уникальные имена пилотов.')
        identity = [p['start'],p['minutes']]
        if not s:
            title = datetime.fromtimestamp(p['start']).strftime('Yassno · '+game+' · %d.%m.%Y %H:%M')
            sheet = self.api.call('',workbook(title))['spreadsheetId']
            s = dict(id=sheet,identity=identity)
            self.save(s)
        if identity != s['identity']:
            raise Issue('Старт или длительность изменились. Отключи прежнюю таблицу и создай новую.')
        url = '/'+s['id']
        if s.get('names') != names:
            self.api.call(url+':batchUpdate',formatting(names,'names' not in s))
            s = dict(s,names=names)
            self.save(s)
        read = url+'/values/'+parse.quote("'Расписание'!H2:J3000")+'?valueRenderOption=UNFORMATTED_VALUE'
        remote = self.api.call(read).get('values',[])
        d = live_data(self.path,p)
        approved={}
        remote_live={}
        if isinstance(self.api,Google) and crew_sheet(self.api,s['id'],True):
            ensure_stats(self.api,s['id'],game)
            ranges=["'Экипаж'!A1:D3000","'Экипаж'!M1:M3000","'Экипаж'!F1:F3000","'Экипаж'!N2:N3000"]
            result=self.api.call(url+'/values:batchGet?'+parse.urlencode(dict(ranges=ranges,valueRenderOption='UNFORMATTED_VALUE'),doseq=True))
            history,raw,board,accepted=[r.get('values',[]) for r in result['valueRanges']]
            approved=approved_edits(accepted)
            self.changes(history)
            while self.local_notes:
                journal(self.api,s['id'],self.alias,'Правка',self.local_notes[0])
                self.local_notes.pop(0)
            self.api.board_size=len(board)
            remote_live=unpack_live(raw,game,p)
            self.shared=remote_live
        local=d
        d=combine_live(local,remote_live,p)
        self.shared=d
        locked = e.completed_stints(d)+d.get('missed',0)+int(bool(d))
        size = len(e.adjusted(p,d))
        if d.get('finished'):
            locked = size
        accept,self.accept = self.accept,False
        new,inputs = merge(p,s,remote,locked,size,accept,approved)
        data = tables(new,d,game)
        with LOCK:
            if self.guest or self.stop.is_set() or e.read_plan(self.path) != p:
                raise Issue('План изменён. Повторяю сверку.')
            if new != p:
                e.save_plan(self.path,new)
        if new == p and inputs == s.get('inputs') and data == getattr(self,'last_data',None) and time.monotonic() - self.last_post < 120:
            self.status = time.strftime('Синхронизировано · %H:%M:%S')
            return
        body=payload(data,s.get('sizes',{}))
        if isinstance(self.api,Google):
            link_stats(self.api,s['id'],len(data[0])-1)
            body['data'].append(stats_range(d,len(data[0])-1,s.get('sizes',{}).get(TABS[0],1)-1))
            n=max(len(remote),len(data[0])-1,s.get('ack_size',0))
            body['data'].append(dict(range="'Экипаж'!O2",values=[[json.dumps(inputs[str(i)],ensure_ascii=False) if str(i) in inputs else ''] for i in range(min(n,2999))]))
            s=dict(s,ack_size=len(remote))
        self.api.call(url+'/values:batchUpdate',body)
        if isinstance(self.api,Google):
            changed=data[0]!=getattr(self,'last_schedule',None)
            publish_board(self,self.api,s['id'],new,local,remote_live,game,self.alias,changed)
            self.last_schedule=data[0]
        self.last_data, self.last_post = data, time.monotonic()
        self.save(dict(s, inputs=inputs, sizes={k:len(v) for k,v in zip(TABS,data)},
                       base={str(i):settings(new,i) for i in range(len(data[0])-1)}))
        self.status = time.strftime('Синхронизировано · %H:%M:%S')

    def run(self,client):
        delay = 5
        while not self.stop.is_set():
            self.wake.clear()
            client = getattr(self,"next_client",None) or client
            self.next_client = None
            self.busy = True
            try:
                if client:
                    self.status = 'Подтверди вход в браузере…'
                    self.api.authorize(client)
                    client = None
                if not self.current_id and not self.api.path.is_file():
                    return
                self.cycle()
                save_results(self)
                delay = 6 if self.shared and not self.shared.get('finished') else 10
            except (Issue,ValueError) as ex:
                self.status = str(ex) if isinstance(ex,Issue) or 'Строка' in str(ex) else 'Проверь данные плана.'
                delay = 20
            except (OSError,ConnectionError):
                self.status = 'Нет связи с Google. Локальный план работает, повторю автоматически.'
                delay = min(120,delay*2)
            except Exception:
                self.status = 'Ошибка обмена. Проверь доступ и структуру таблицы.'
                delay = 30
            finally:
                self.busy = False
            if client or not self.current_id or self.stop.is_set():
                return
            self.wake.wait(delay)


def service(path):
    if path not in services:
        services[path] = Team(path)
    return services[path]


def resume(folder):
    for game in ('rf2','lmu','iracing'):
        path = folder / (game+'.json')
        if e.guest_file(path).exists() or path.is_file() and (PRIVATE/(game+'.json')).is_file():
            team = service(path)
            if team.guest or team.state and team.api.path.is_file():
                team.start()



def team_view(page,tab=0):
    import tkinter as tk
    from tkinter import ttk
    team=page.bridge
    sid=team.current_id
    ui=page.ui
    win=tk.Toplevel(page)
    win.title('Эндуранс · Команда')
    win.geometry('1050x610')
    win.minsize(720,420)
    win.configure(bg=ui.UI_BG,padx=16,pady=14)
    win.transient(page.winfo_toplevel())
    header=tk.Frame(win,bg=ui.UI_BG)
    header.pack(fill='x')
    page.label(header,'Команда   ·   '+ui.GAMES[page.game],16,bold=True).pack(side='left')
    ttk.Button(header,text='Открыть в Google',command=lambda:webbrowser.open(
        'https://docs.google.com/spreadsheets/d/'+sid+'/edit')).pack(side='right')
    status=page.label(win,'',10,ui.UI_DIM)
    status.pack(fill='x',pady=6)
    tabs=tk.Frame(win,bg=ui.UI_BG)
    tabs.pack(fill='x',pady=(0,8))
    body=tk.Frame(win,bg=ui.UI_BG)
    body.pack(fill='both',expand=True)
    body.rowconfigure(0,weight=1)
    body.columnconfigure(0,weight=1)
    tree=ttk.Treeview(body,show='headings',style='Card.Treeview')
    y=ttk.Scrollbar(body,orient='vertical',command=tree.yview)
    x=ttk.Scrollbar(body,orient='horizontal',command=tree.xview)
    tree.configure(yscrollcommand=y.set,xscrollcommand=x.set)
    tree.grid(row=0,column=0,sticky='nsew')
    y.grid(row=0,column=1,sticky='ns')
    x.grid(row=1,column=0,sticky='ew')
    page.label(win,'Расписание редактируется на странице «Эндуранс». Журнал показывает время UTC и выбранные имена участников.',9,ui.UI_DIM,wraplength=680).pack(fill='x',pady=(8,0))
    buttons=[]
    shown=None
    current=None
    def render(index):
        nonlocal shown,current
        data=team.reader.snapshot if team.guest else getattr(team,'last_data',None)
        if team.guest:
            data=data[1] if data and data[0]==sid else None
        status.configure(text=team.status if data else 'Жду данные   ·   '+team.status)
        if not data and index!=5:
            return
        rows=(team.history or [CREW_HEADER]) if index==5 else data[index]
        if current==index and rows==shown:
            return
        scroll=tree.yview()[0] if current==index else 0
        left=tree.xview()[0] if current==index else 0
        for j,b in enumerate(buttons):
            b.configure(style="Launch.TButton" if j==index else "TButton")
        current=index
        shown=rows
        tree.delete(*tree.get_children())
        widths=([72,190,154,158,105,110,135,174,110,110],[185,212,125,124,96,135],
                [110,315,200,165,165,155],[210,200,185,170],[180,180,185,145,180,90,90,90,90],[135,150,155,450])[index]
        if index==0 and not any(any(r[7:]) for r in rows[1:]):
            widths=widths[:7]
        cols=[str(j) for j in range(len(widths))]
        tree.configure(columns=cols)
        def cells(row):
            return [str(v)[:180] if v is not None else '' for v in row[:len(cols)]]
        for j,col in enumerate(cols):
            tree.heading(col,text=cells(rows[0])[j] if j<len(rows[0]) else '',anchor='w')
            tree.column(col,width=widths[j],minwidth=widths[j],anchor='w')
        for row in (reversed(rows[1:]) if index==5 else rows[1:]):
            tree.insert('','end',values=cells(row))
        if len(rows)==1:
            tree.insert('','end',values=['—','','Пока нет данных'])
        tree.yview_moveto(scroll)
        tree.xview_moveto(left)
    for i,name in enumerate(TABS+['Журнал']):
        b=ttk.Button(tabs,text=name,command=lambda i=i:render(i))
        b.pack(side='left',padx=(0,4))
        buttons.append(b)
    def tick():
        if team.current_id!=sid or team.stop.is_set():
            win.destroy()
            return
        render(tab if current is None else current)
        win.after(1000,tick)
    tick()


def invite_field(win,background,initial=''):
    import tkinter as tk
    from tkinter import ttk, messagebox
    row=tk.Frame(win,bg=background)
    row.pack(fill='x',pady=(10,4))
    entry=ttk.Entry(row,width=48)
    entry.pack(side='left',fill='x',expand=True)
    entry.insert(0,initial)

    def paste(event=None):
        try:
            value=entry.clipboard_get().strip()
        except tk.TclError:
            value=''
        if value:
            entry.delete(0,'end')
            entry.insert(0,value)
            entry.icursor('end')
            entry.xview_moveto(0)
        else:
            messagebox.showwarning('Приглашение','Скопируй ссылку Yassno или Google Таблиц.',parent=win)
        entry.focus_set()
        return 'break'

    def shortcut(event):
        # Windows reports the same virtual key for V and Cyrillic М.
        if event.keycode==86 and entry.tk.call('tk','windowingsystem')=='win32':
            return paste()

    entry.bind('<Control-KeyPress>',shortcut)
    entry.bind('<<Paste>>',paste)
    menu=tk.Menu(entry,tearoff=False)
    menu.add_command(label='Вставить ссылку',command=paste)
    entry.bind('<Button-3>',lambda event:menu.tk_popup(event.x_root,event.y_root))
    ttk.Button(row,text='Вставить ссылку',command=paste).pack(side='left',padx=(8,0))
    entry.focus_set()
    return entry


def dialog(page,invited=None):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    page.bridge = team = service(page.owner_path)
    preview=[]
    win = tk.Toplevel(page)
    win.title('Эндуранс · Google Таблицы')
    win.transient(page.winfo_toplevel())
    win.configure(bg=page.ui.UI_PANEL,padx=22,pady=18)
    win.resizable(False,False)
    win.grab_set()
    def line(text, size=10, color=None):
        label = page.label(win,text,size,color or page.ui.UI_FG,wraplength=550,justify='left')
        label.pack(fill='x',pady=4)
        return label
    line('Командная таблица   ·   '+page.ui.GAMES[page.game],16)
    status = line('',11,page.ui.UI_DIM)
    line('Организатор создаёт таблицу и отправляет ссылку пилотам. Редакторы меняют будущие стинты двойным кликом по строке расписания.')
    line('Вход пилота через Google и обновление сессии проходят через Cloudflare. Лаунчер читает командную таблицу напрямую каждые 6–10 секунд.',9,page.ui.UI_DIM)
    prefs=tk.Frame(win,bg=page.ui.UI_PANEL)
    prefs.pack(fill='x',pady=4)
    page.label(prefs,'Имя в журнале',10).pack(side='left')
    nick=ttk.Combobox(prefs,values=page.plan['names'][:page.plan['count']],width=19)
    nick.set(team.alias)
    nick.pack(side='left',padx=8)
    def remember(event=None):
        team.remember(nick.get(),bool(team.current_id and team.prefs.get('share')==team.current_id))
    nick.bind('<FocusOut>',remember)
    nick.bind('<<ComboboxSelected>>',remember)
    if team.guest:
        share=tk.BooleanVar(value=team.prefs.get('share')==team.guest)
        def toggle():
            if not share.get():
                team.remember(nick.get(),False)
                return
            if team.joining or not messagebox.askokcancel('Передача данных',
                    'Передавать старт, имя пилота, пит-стопы и данные машины в эту командную таблицу? '
                    'Для записи нужен редактор. Разрешение Google позволяет читать, создавать, менять '
                    'и удалять все доступные аккаунту таблицы.',parent=win):
                share.set(False)
                return
            team.alias=nick.get().strip()[:24] or team.alias
            result=team.submit_stint(None,None,None)
            def done():
                if not result:
                    win.after(250,done)
                elif result[0]:
                    share.set(False)
                    messagebox.showwarning('Передача данных',result[0],parent=win)
            win.after(250,done)
        ttk.Checkbutton(prefs,text='Передавать гонку команде',variable=share,command=toggle).pack(side='left')
    initial=invite_url(page.game,invited or team.guest) if invited or team.guest else ''
    entry=invite_field(win,page.ui.UI_PANEL,initial)
    def choose():
        return filedialog.askopenfilename(parent=win,title='OAuth · Desktop app',filetypes=[('Google OAuth','*.json')])
    def join():
        try:
            value=entry.get().strip()
            if value.lower().startswith('yassno:'):
                game,sid=parse_invite(value)
                if game!=page.game:
                    win.destroy()
                    show_invite(page.app,game,sid)
                    return
            else:
                sid=sheet_id(value)
            own=sid==team.state.get('id')
            team.join(sid,False,preview)
        except (Issue,OSError,ValueError,KeyError) as ex:
            messagebox.showwarning('Подключение',str(ex) if isinstance(ex,Issue) else 'Не удалось открыть приглашение.',parent=win)
    actions=tk.Frame(win,bg=page.ui.UI_PANEL)
    actions.pack(fill='x',pady=4)
    connect_btn=ttk.Button(actions,text='Подключиться по ссылке',command=join)
    connect_btn.pack(side='left')
    signin=ttk.Button(actions,text='Войти через Google',command=team.sign_in)
    signin.pack(side='left',padx=8)
    def show():
        win.destroy()
        team_view(page)
    inspect=ttk.Button(actions,text='Данные команды',command=show)
    inspect.pack(side='left')
    detail=line('',9,page.ui.UI_DIM)
    line('При подключении по ссылке обмен с твоей таблицей приостанавливается. Вернуться можно кнопкой «Выйти из команды».',9,page.ui.UI_DIM)
    bar = tk.Frame(win,bg=page.ui.UI_PANEL)
    bar.pack(fill='x',pady=10)
    def button(title,fn):
        b = ttk.Button(bar,text=title,command=fn)
        b.pack(side='left',padx=(0,5))
        return b
    def connect():
        if not page.path.is_file():
            messagebox.showinfo('План','Сначала нажми «Рассчитать».',parent=win)
            return
        path = choose()
        if path:
            try:
                client_file(path)
            except Issue as ex:
                messagebox.showerror('Google',str(ex),parent=win)
                return
            team.start(path)
    def url():
        return 'https://docs.google.com/spreadsheets/d/'+team.current_id+'/edit'
    def copy():
        win.clipboard_clear()
        win.clipboard_append(url())
        clip.configure(text='Скопировано')
    def unlink():
        if team.guest:
            team.leave()
            win.destroy()
            page.rebuild()
            return
        if messagebox.askyesno('Отключить','Остановить обмен и удалить локальный ключ? Таблица и выданные права останутся в Google.',parent=win):
            team.disconnect()
            win.destroy()
    def resolve():
        if messagebox.askyesno('Конфликт','Принять спорные изменения из таблицы вместо локальных?',parent=win):
            team.accept = True
            team.start()
    auth = button('Создать командную таблицу',connect)
    view = button('Открыть',lambda:webbrowser.open(url()))
    clip = button('Ссылка Google',copy)
    off = button('Отключить',unlink)
    fix = ttk.Button(win,text='Принять правки команды',command=resolve)
    previous=team.guest
    def refresh():
        if not win.winfo_exists():
            return
        if preview:
            sid,p=preview.pop()
            own=sid==team.state.get('id')
            info=(page.ui.GAMES[page.game]+'   ·   '+datetime.fromtimestamp(p['start']).strftime('%d.%m.%Y %H:%M')+
                  '   ·   '+e.clock(p['minutes']*60)+'\n\n'+'  ·  '.join(p['names'][:p['count']]))
            if sid==team.current_id:
                messagebox.showinfo('Ты организатор' if own else 'Уже подключено',info,parent=win)
                win.destroy()
                return
            if messagebox.askyesno('Подключиться к команде?',info+'\n\nПерейти на командное расписание? Личный план сохранится.',parent=win):
                try:
                    if own:
                        team.leave()
                    else:
                        team.activate(sid,p)
                except OSError:
                    messagebox.showerror('Эндуранс','Не удалось сохранить расписание.',parent=win)
                else:
                    win.destroy()
                    page.rebuild()
                    return
        if team.guest and team.guest!=previous:
            win.destroy()
            page.rebuild()
            return
        status.configure(text=('Пилот · ' if team.guest else 'Организатор · ' if team.state else '')+team.status+(' · '+team.api.style_warning if not team.guest and getattr(team.api,'style_warning','') else ''))
        detail.configure(text=team.join_status or 'Вставь приглашение Yassno или ссылку на командную Google Таблицу.')
        signin.configure(text='Сменить аккаунт пилота' if team.reader.path.is_file() else 'Войти через Google',
                         state='disabled' if team.joining else 'normal')
        inspect.configure(state='normal' if team.current_id else 'disabled')
        connect_btn.configure(state='disabled' if team.joining or team.busy and not team.current_id else 'normal')
        auth.configure(text='Вход организатора' if team.state or team.guest else 'Создать командную таблицу')
        off.configure(text='Выйти из команды' if team.guest else 'Отключить')
        for b in (view,clip):
            b.configure(state='normal' if team.current_id else 'disabled')
        auth.configure(state='disabled' if team.busy or team.guest or team.joining else 'normal')
        off.configure(state='normal' if not team.joining and (team.current_id or team.busy or team.api.path.is_file()) else 'disabled')
        if not team.guest and team.status.startswith('Конфликт'):
            fix.pack(anchor='w')
        else:
            fix.pack_forget()
        win.after(450,refresh)
    refresh()
    if invited:
        win.after(150,lambda:join() if entry.get()==initial else None)
