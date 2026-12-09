"""SAURES CRM Desktop source entrypoint, Windows WebView2 (pywebview)."""
import sys
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
from pathlib import Path
from contextlib import nullcontext
import desktop_core as core
import server


def choose(root, home):
    result = {}
    try:
        settings = core.load_config(home)
    except (OSError, ValueError, KeyError) as e:
        messagebox.showwarning('Настройки', f'Не удалось прочитать настройки: {e}', parent=root)
        settings = core.config('demo')
    root.title('SAURES CRM — запуск')
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24); panel.pack(fill='both', expand=True)
    ttk.Label(panel, text='SAURES CRM', font=('Segoe UI', 22, 'bold')).pack(anchor='w')
    ttk.Label(panel, text=f'{server.VERSION} · тестовая настольная версия').pack(anchor='w', pady=(2, 15))
    mode = tk.StringVar(value=settings['mode']); address = tk.StringVar(value=settings['address'])
    for value, label in [('demo','Демонстрационная база (синтетические данные)'), ('local','Пустая локальная база (для тестирования)'), ('remote','Подключение к корпоративному HTTPS-серверу')]:
        ttk.Radiobutton(panel, text=label, variable=mode, value=value).pack(anchor='w', pady=4)
    ttk.Label(panel, text='Адрес сервера:').pack(anchor='w', pady=(12, 3))
    addr = ttk.Entry(panel, textvariable=address, width=52); addr.pack(fill='x')
    def refresh(*_): addr.configure(state='normal' if mode.get() == 'remote' else 'disabled')
    mode.trace_add('write', refresh); refresh()
    ttk.Label(panel, text='Данные хранятся отдельно от программы:\n'+str(home), wraplength=420).pack(anchor='w', pady=12)
    ttk.Label(panel, text='Alpha: не используйте рабочие данные. Удалённый режим требует отдельно подготовленного сервера.', wraplength=420).pack(anchor='w', pady=(0, 12))
    buttons = ttk.Frame(panel); buttons.pack(fill='x', pady=(0,8))
    def do_backup():
        try:
            m=mode.get(); core.db_path(home,m)
            target=filedialog.asksaveasfilename(parent=root, title='Сохранить резервную копию (новый файл)', defaultextension='.zip', filetypes=[('ZIP','*.zip')])
            if target:
                core.backup(home,m,Path(target)); messagebox.showinfo('Резервирование','Копия создана. Храните её в защищённом месте (архив не шифруется).',parent=root)
        except Exception as e: messagebox.showerror('Ошибка',str(e),parent=root)
    def do_restore():
        try:
            m=mode.get(); core.db_path(home,m)
            archive=filedialog.askopenfilename(parent=root,title='Проверенный архив CRM',filetypes=[('ZIP','*.zip')]);
            if not archive:return
            target=filedialog.asksaveasfilename(parent=root,title='Восстановить в НОВЫЙ файл (не активная база)',defaultextension='.sqlite3',filetypes=[('SQLite','*.sqlite3')]);
            if target:
                core.restore_copy(Path(archive),Path(target),m);messagebox.showinfo('Восстановление','Копия восстановлена. Активная база не изменена. Для переключения см. инструкцию.',parent=root)
        except Exception as e:messagebox.showerror('Ошибка',str(e),parent=root)
    ttk.Button(buttons,text='Резервная копия',command=do_backup).pack(side='left',padx=(0,8))
    ttk.Button(buttons,text='Восстановить в файл',command=do_restore).pack(side='left')
    def launch():
        try:
            d=core.config(mode.get(),address.get()); pw=None
            if d['mode']=='local' and core.needs_password(core.db_path(home,'local')):
                pw=simpledialog.askstring('Администратор','Создайте пароль admin (12–250 символов):',show='*',parent=root)
                if pw is None:return
                if not 12<=len(pw)<=250:raise ValueError('Длина пароля: 12–250 символов')
                repeat=simpledialog.askstring('Администратор','Повторите пароль:',show='*',parent=root)
                if pw!=repeat:raise ValueError('Пароли не совпадают')
            core.save_config(home,d); result.update(settings=d,password=pw); root.destroy()
        except Exception as e:messagebox.showerror('Ошибка настройки',str(e),parent=root)
    bottom=ttk.Frame(panel);bottom.pack(fill='x',pady=(10,0))
    ttk.Button(bottom,text='Выход',command=root.destroy).pack(side='right')
    ttk.Button(bottom,text='Открыть CRM',command=launch).pack(side='right',padx=8)
    root.mainloop()
    return result


def show_error(text):
    root=tk.Tk();root.withdraw();messagebox.showerror('SAURES CRM',text,parent=root);root.destroy()


def main():
    if sys.platform != 'win32':
        print('Desktop WebView2 is intended for Windows. Use launch.py on this OS.',file=sys.stderr);return 1
    try:
        import webview
    except ImportError:
        show_error('Не установлен pywebview. Используйте собранный пакет или инструкцию разработки.');return 1
    home=core.data_home()
    try:
        with core.instance_lock(home):
            root=tk.Tk(); choice=choose(root,home)
            if not choice:return 0
            d=choice['settings']; mode=d['mode']
            context= nullcontext(d['address']) if mode=='remote' else core.local_server(home,mode,choice.pop('password',None))
            with context as url:
                # No JS-to-Python bridge. Keep TLS certificate validation enabled.
                webview.create_window('SAURES CRM — '+{'demo':'Демо','local':'Локально','remote':'Сервер'}[mode],url,width=1360,height=860,min_size=(900,600))
                webview.start(gui='edgechromium',debug=False,private_mode=True)
    except Exception as e:
        show_error(str(e)+'\nПроверьте наличие Microsoft Edge WebView2 Runtime и инструкцию.');return 1
    return 0

def smoke(path):
    import json, tempfile, urllib.request
    result = {'status':'error'}
    try:
        with tempfile.TemporaryDirectory() as td, core.local_server(Path(td), 'demo') as url:
            with urllib.request.urlopen(url+'api/v1/health',timeout=5) as r:
                health=json.load(r)
            with urllib.request.urlopen(url,timeout=5) as r:
                if b'SAURES CRM' not in r.read():raise RuntimeError('Missing UI')
            if health['version']!=server.VERSION:raise RuntimeError('Version mismatch')
            if getattr(sys,'frozen',False):import webview
            result={'status':'ok','version':server.VERSION,'frozen':bool(getattr(sys,'frozen',False)),'gui_tested':False}
    except Exception as e:result['error']=str(e)
    Path(path).write_text(json.dumps(result),encoding='utf-8')
    return 0 if result['status']=='ok' else 1

if __name__=='__main__':
    raise SystemExit(smoke(sys.argv[2]) if len(sys.argv)==3 and sys.argv[1]=='--self-test' else main())
