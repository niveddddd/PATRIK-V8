"""PATRIK Link. Explicit foreground session only, one client per session."""
import os,sys,time,ssl,ipaddress,secrets,hmac,json,base64,io,threading,datetime,hashlib,subprocess,shutil,ctypes,queue,tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import psutil,requests,qrcode
from cryptography import x509
from cryptography.hazmat.primitives import serialization,hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from PIL import ImageGrab,ImageTk
import tkinter as tk
from tkinter import ttk,messagebox,filedialog

V8=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(V8))
PROJECTS=['CloudAttendance','Eye-Care Focus Assistant','Health Analyzer','internship finder','student_chatbot_web']
ROOT=Path(os.getenv('PATRIK_PROJECT_ROOT', str(Path.home() / 'Projects')))
PORT=8779
def local():
    s=requests.Session();s.trust_env=False
    return s
def ready():
    try:
        r=local().get('http://127.0.0.1:8766/api/healthz',timeout=3,allow_redirects=False).json()
        return r.get('desktop_build')=='patrik-v8' and r.get('ok') and r.get('emergency_stop') is False
    except Exception:return False

def addresses():
    return [i.address for rows in psutil.net_if_addrs().values() for i in rows if i.family.name=='AF_INET' and any(ipaddress.ip_address(i.address) in ipaddress.ip_network(n) for n in ['10.0.0.0/8','192.168.0.0/16','172.16.0.0/12'])]

def context(ip):
    now=datetime.datetime.now(datetime.timezone.utc)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Patrik Link')])
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=5))
        .not_valid_after(now+datetime.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]),False).sign(key,hashes.SHA256()))
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory() as tmp:
        f=Path(tmp)/'identity.pem'
        f.write_bytes(cert.public_bytes(serialization.Encoding.PEM)+key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        ctx.load_cert_chain(str(f))
    return ctx,base64.b64encode(cert.fingerprint(hashes.SHA256())).decode()

def summary():
    b=psutil.sensors_battery();m=psutil.virtual_memory();d=psutil.disk_usage('C:/')
    return dict(cpu=round(psutil.cpu_percent(.25)),ram=round(m.percent),free=round(d.free/2**30,1),battery=round(b.percent) if b else None,plugged=bool(b and b.power_plugged),uptime=round((time.time()-psutil.boot_time())/3600,1))
def processes():
    rows={}
    for p in psutil.process_iter(['name','memory_info']):
        if p.info['memory_info']:
            n=p.info['name'] or 'Unknown'
            rows[n]=rows.get(n,0)+p.info['memory_info'].rss
    return '\n'.join(f'{n}  ·  {v//1048576} MB' for n,v in sorted(rows.items(),key=lambda x:-x[1])[:8])
def ai(prompt):
    if not 1<=len(prompt)<=14000:raise ValueError
    r=local().post('http://127.0.0.1:11434/api/chat',json={'model':'llama3.2:3b','stream':False,'options':{'num_predict':420},'messages':[{'role':'system','content':'You are Patrik, a concise personal assistant. Use the user language. You have no tools. Never claim to have taken any action.'},{'role':'user','content':prompt}]},timeout=95,allow_redirects=False)
    r.raise_for_status()
    return r.json()['message']['content']
def allowed_project(i):
    if type(i)!=int or not 0<=i<len(PROJECTS):raise ValueError
    p=ROOT/PROJECTS[i]
    if p.resolve()!=p or not p.is_dir():raise ValueError
    return p
def diagnose(topic):
    if topic=='ram':return processes()
    if topic=='drivers':
        from modules.specific_diagnostics import driver_problems
        return json.dumps(driver_problems(),default=str)[:3000]
    if topic not in ('audio','microphone','camera','network','bluetooth','update'):raise ValueError
    from modules.autonomous_engineer import investigate,format_report
    return format_report(investigate(topic,repair=False))[:4200]

class Session:
    def __init__(self,ip,ask,log):
        self.ip=ip;self.ask=ask;self.log=log
        self.code=secrets.token_urlsafe(24);self.key='';self.deadline=time.monotonic()+180
        self.end=time.monotonic()+8*3600;self.lock=threading.Lock();self.closed=False
        self.modern=False
        self.sequence=0
        self.recent=[]
        self.ctx,self.pin=context(ip)
    def check(self):
        if self.closed or time.monotonic()>self.end or not ready():raise PermissionError
    def approve(self,label):
        if not self.ask(label):raise PermissionError
        self.check()
    def validate_request(self,d):
        with self.lock:
            now=time.time()
            self.recent=[x for x in self.recent if now-x<1]
            if (len(self.recent)>=15 or type(d.get('seq')) is not int or d['seq']<=self.sequence
                or type(d.get('ts')) is not int or abs(now-d['ts'])>20):
                raise PermissionError
            self.sequence=d['seq']
            self.recent.append(now)

    def desktop(self,d):
        from modules.screen_control import _is_secure_or_locked_desktop,capture_screen_bytes
        if _is_secure_or_locked_desktop():raise PermissionError
        cmd=d['cmd']
        if cmd=='frame':
            lower=d.get('low') is True
            shot=capture_screen_bytes(45 if lower else 68,720 if lower else 1280,'JPEG')
            self.check()
            if not shot.get('ok') or _is_secure_or_locked_desktop():raise PermissionError
            return {'image':base64.b64encode(shot['bytes']).decode()}
        if cmd=='open':
            from modules.windows_control import launch_application
            app=d['app']
            if app not in ('chrome','notepad','calculator','vscode','edge','paint','explorer'):raise PermissionError
            result=launch_application(app)
            return {'text':('Launch requested for '+app) if result.get('ok') else result.get('error','Launch failed')}
        if cmd=='search':
            from urllib.parse import quote_plus
            q=d['text'].strip()
            if not 0<len(q)<=240:raise ValueError
            os.startfile('https://www.google.com/search?q='+quote_plus(q))
            return {'text':'Search opened in your default browser'}
        import pyautogui as ui
        ui.FAILSAFE=True
        if cmd=='text':
            text=d['text']
            if not 0<len(text)<=250 or not text.isprintable():raise ValueError
            import win32gui,win32process
            hwnd=win32gui.GetForegroundWindow()
            proc=psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name().lower()
            if proc not in ('notepad.exe','winword.exe','wordpad.exe'):raise PermissionError
            import uiautomation as auto
            with auto.UIAutomationInitializerInThread():
                control=auto.GetFocusedControl()
                if control.IsPassword or win32gui.GetForegroundWindow()!=hwnd:raise PermissionError
                for ch in text:
                    if self.closed or win32gui.GetForegroundWindow()!=hwnd:raise PermissionError
                    auto.SendUnicodeChar(ch)
        elif cmd=='click':
            x,y=d['x'],d['y']
            if not (0<=x<=1 and 0<=y<=1):raise ValueError
            w,h=ui.size()
            ui.click(round(x*(w-1)),round(y*(h-1)))
        elif cmd=='scroll':
            ui.scroll(max(-5,min(5,int(d['amount']))))
        elif cmd=='move':
            ui.moveRel(*(max(-200,min(200,int(d[k]))) for k in ('dx','dy')))
        else:raise PermissionError
        return {'text':'Input sent'}

    def call(self,d,auth,addr):
        self.check()
        cmd=d['cmd']
        if cmd=='pair':
            with self.lock:
                if not self.code or time.monotonic()>self.deadline or not hmac.compare_digest(self.code,auth):raise PermissionError
                modern=d.get('version')==2
                if modern and d.get('idToken'):
                    from config import SecretStore
                    from remote.google_login import _verify
                    client=SecretStore.get('google_web_id')
                    owner=SecretStore.get('google_owner')
                    if not owner or not client or _verify(d['idToken'],client,None)!=owner:
                        raise PermissionError
                capabilities=' Allow screen preview, mouse, text, app launch and media until disconnect?' if modern else ' Only accept if you just scanned this QR.'
                self.approve('Pair the phone at '+addr+' for this session?'+capabilities)
                if time.monotonic()>self.deadline:raise PermissionError
                self.modern=modern
                self.code='';self.key=secrets.token_urlsafe(32);self.log('Phone connected · '+addr)
                return {'key':self.key}
        if not self.key or not hmac.compare_digest(self.key,auth):raise PermissionError
        if self.modern:
            self.validate_request(d)
            if cmd in ('frame','click','text','scroll','open','search','move'):
                return self.desktop(d)
        if cmd=='disconnect':
            self.closed=True;self.log('Pairing revoked');return {'text':'Disconnected'}
        if cmd=='status':return summary()
        self.log('Request · '+cmd[:24])
        if cmd=='ai':return {'text':ai(d['text'])}
        if cmd=='diagnose':return {'text':diagnose(d['topic'])}
        if cmd=='media':
            vk={'next':176,'previous':177,'play':179,'up':175,'down':174,'mute':173}[d['action']]
            for flags in (1,3):ctypes.windll.user32.keybd_event(vk,0,flags,0)
            return {'text':'Media key sent'}
        if cmd=='projects':
            return {'text':'\n'.join(n+'  ·  '+('Ready' if (ROOT/n/'Start.cmd').is_file() else 'Missing launcher') for n in PROJECTS)}
        if cmd in ('launch','code','check'):
            p=allowed_project(d['index'])
            if cmd=='check':
                errors=[];count=0
                for folder,dirs,files in os.walk(p):
                    dirs[:]=[v for v in dirs if v not in ('venv','.git','node_modules','.venv','dist','__pycache__')]
                    for fn in files:
                        f=Path(folder)/fn
                        if f.suffix!='.py' or f.is_symlink():continue
                        count+=1
                        try:compile(f.read_bytes(),fn,'exec')
                        except SyntaxError as e:errors.append(f'{fn}:{e.lineno} {e.msg}')
                return {'text':f'{count} Python files checked. '+('\n'.join(errors) if errors else 'No syntax errors found.')}
            self.approve(('Run Start.cmd for ' if cmd=='launch' else 'Open in VS Code: ')+p.name+'?')
            if cmd=='launch':os.startfile(p/'Start.cmd')
            else:
                exe=Path(os.environ['LOCALAPPDATA'])/'Programs/Microsoft VS Code/Code.exe'
                if not exe.exists():return {'text':'VS Code user installation not found.'}
                subprocess.Popen([str(exe),str(p)])
            return {'text':'Launch requested for '+p.name}
        if cmd=='screen':
            self.approve('Share one screenshot of your primary display with your paired phone?')
            from modules.screen_control import _is_secure_or_locked_desktop
            if _is_secure_or_locked_desktop():raise PermissionError
            im=ImageGrab.grab();im.thumbnail((1440,1000));b=io.BytesIO();im.convert('RGB').save(b,'JPEG',quality=80)
            return {'image':base64.b64encode(b.getvalue()).decode()}
        if cmd=='clipboard':
            self.approve('Send current laptop clipboard text to the paired phone?')
            return {'text':self.ask('GET_CLIP')[:12000]}
        if cmd=='paste':
            self.approve('Replace laptop clipboard with text from the paired phone?')
            self.ask(('SET_CLIP',d['text'][:12000]));return {'text':'Copied to laptop'}
        if cmd=='send':
            raw=base64.b64decode(d['data'],validate=True)
            if len(raw)>5242880:raise ValueError
            self.approve('Save a file from the paired phone ('+str(len(raw))+' bytes)? It will not be opened.')
            path=self.ask('SAVE_FILE')
            if not path:raise PermissionError
            self.check()
            with open(path,'xb') as f:f.write(raw)
            return {'text':'File saved'}
        if cmd=='receive':
            path=self.ask('PICK_FILE')
            if not path:raise PermissionError
            self.check()
            with open(path,'rb') as f:raw=f.read(5242881)
            if len(raw)>5242880:return {'text':'Choose a file under 5 MB.'}
            return {'data':base64.b64encode(raw).decode(),'name':Path(path).name}
        raise ValueError

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        status=200
        try:
            if self.path!='/link' or self.headers.get('Content-Type')!='application/json':raise ValueError
            size=int(self.headers['Content-Length'])
            if not 0<size<=7100000:raise ValueError
            d=json.loads(self.rfile.read(size))
            result=self.server.session.call(d,self.headers.get('Authorization',''),self.client_address[0])
        except PermissionError:status=403;result={'error':'Access denied, expired, or Patrik stopped. Check the LOQ.'}
        except Exception as e:status=400;result={'error':'Request failed: '+type(e).__name__}
        raw=json.dumps(result).encode()
        self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
class Server(ThreadingHTTPServer):
    def get_request(self):
        s,a=super().get_request();s.settimeout(8)
        return self.session.ctx.wrap_socket(s,server_side=True,do_handshake_on_connect=False),a

def window():
    root=tk.Tk();root.title('PATRIK  /  Phone link');root.geometry('490x690');root.configure(bg='#0c1424')
    def label(text,size=11,color='#becce5'):
        x=tk.Label(root,text=text,font=('Segoe UI',size),bg='#0c1424',fg=color,wraplength=445)
        x.pack(pady=5);return x
    label('PATRIK   /   LINK',20,'#73eaca')
    label('Choose your private Wi-Fi or hotspot. Keep this window open while connected.')
    ips=addresses()
    ip=ttk.Combobox(root,values=ips,state='readonly');ip.pack()
    if ips:ip.current(0)
    state=label('Offline',11,'#82f3cf')
    art=label('Start a session to display a private pairing QR.')
    log=label('Pairing codes last 3 minutes. Connections last up to 8 hours.')
    server=None
    def stop():
        nonlocal server
        if server:
            server.session.closed=True;server.session.key='';server.shutdown();server.server_close();server=None
        art.configure(image='',text='Disconnected');art.image=None;state.config(text='Offline')
    def ask(action):
        answer=queue.Queue()
        def show():
            if isinstance(action,tuple):
                root.clipboard_clear();root.clipboard_append(action[1]);value=True
            elif action=='GET_CLIP':value=root.clipboard_get()
            elif action=='SAVE_FILE':value=filedialog.asksaveasfilename(title='Save phone file under a new name',initialfile='received.bin')
            elif action=='PICK_FILE':value=filedialog.askopenfilename(title='Choose a file to send to your phone (5 MB max)')
            else:value=messagebox.askyesno('PATRIK Link',action,default='no',parent=root)
            answer.put(value)
        root.after(0,show)
        return answer.get(timeout=85)
    def update(msg):
        def paint():
            log.config(text=msg)
            if msg.startswith('Phone connected'):
                art.configure(image='',text='Paired');art.image=None;state.configure(text=msg)
        root.after(0,paint)
    def start():
        nonlocal server
        stop()
        if not ready():state.config(text='Start PATRIK v8 and check Emergency Stop first.');return
        if ip.get() not in addresses():state.config(text='Reconnect to Wi-Fi and reopen this window.');return
        try:
            sess=Session(ip.get(),ask,update)
            server=Server((sess.ip,PORT),Handler);server.session=sess
            threading.Thread(target=server.serve_forever,daemon=True).start()
            img=qrcode.make('P9|'+sess.ip+'|'+sess.pin+'|'+sess.code,box_size=7,border=4)
            photo=ImageTk.PhotoImage(img.get_image());art.config(image=photo,text='');art.image=photo
            state.config(text='Scan in Patrik Mobile • keep this code private')
            log.config(text='Allow only the phone you just paired.')
            def expire():
                if server and server.session is sess and sess.key:
                    art.configure(image='',text='Connected • use Stop to revoke access')
                    art.image=None
                    state.configure(text='Remote control active' if sess.modern else 'Phone connected')
                if server and server.session is sess and (sess.closed or time.monotonic()>sess.end or (sess.code and time.monotonic()>sess.deadline)):stop()
                elif server and server.session is sess:root.after(1000,expire)
            expire()
        except Exception as e:stop();state.config(text=str(e)[:100])
    buttons=tk.Frame(root,bg='#0c1424');buttons.pack(pady=10)
    for name,fn,color in [('New pairing',start,'#7cf4cf'),('Disconnect',stop,'#ffb3ae')]:
        tk.Button(buttons,text=name,command=fn,bg=color,fg='#091724',font=('Segoe UI',11,'bold'),padx=12,pady=7).pack(side='left',padx=8)
    root.protocol('WM_DELETE_WINDOW',lambda:(stop(),root.destroy()))
    root.mainloop()
if __name__=='__main__':window()
