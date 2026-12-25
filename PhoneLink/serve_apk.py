import http.server,threading,secrets,socket,hashlib,tkinter as tk,qrcode
from pathlib import Path
from PIL import ImageTk
data=(Path.home()/'Downloads/Patrik-Mobile.apk').read_bytes()
assert hashlib.sha256(data).hexdigest().upper()=='DECD063C9B4B2363311BC05ED178D9C3F2F54DA9C4FB1D69F9DE33A395C85B25'
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
    s.connect(('192.0.2.1',80))
    host=s.getsockname()[0]
path='/'+secrets.token_urlsafe(18)+'/Patrik-Mobile.apk'
class Download(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path!=path:return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type','application/vnd.android.package-archive')
        self.send_header('Content-Disposition','attachment; filename="Patrik-Mobile.apk"')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        root.after(0,lambda:msg.configure(text='File sent. Open Downloads on your Redmi.'))
server=http.server.ThreadingHTTPServer((host,8783),Download)
threading.Thread(target=server.serve_forever,daemon=True).start()
root=tk.Tk();root.title('Install PATRIK Mobile');root.configure(bg='white')
tk.Label(root,text='PATRIK   /   Android download',font=('Segoe UI',18,'bold'),bg='white',fg='#10344c').pack(pady=16)
qr=ImageTk.PhotoImage(qrcode.make('http://'+host+':8783'+path,box_size=8).get_image())
tk.Label(root,image=qr).pack(padx=26)
msg=tk.Label(root,text='Same Wi-Fi • Scan with the Redmi camera',bg='white',font=('Segoe UI',12));msg.pack(pady=10)
tk.Label(root,text='Closes in 10 minutes. Close this window to stop sharing.',bg='white').pack(pady=12)
root.after(600000,root.destroy)
root.mainloop()
server.shutdown()
