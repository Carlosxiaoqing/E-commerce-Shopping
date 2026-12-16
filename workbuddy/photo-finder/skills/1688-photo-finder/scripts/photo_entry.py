"""WorkBuddy single-attached-photo entry, reused 0.4.0 official discovery."""
import argparse
import ctypes as c
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import market_1688 as market

SERVICE = b"com.carlosxiaoqing.workbuddy.1688-photo"
ACCOUNT = b"read-only-photo"
AUTH_URL = "https://clawhub.1688.com/"
NATIVE = "/usr/bin/osascript"
PURPOSE = "同意我在「1688 拍照找货」这项任务里，主动发送的商品图经本机处理后只发给 1688 做只读图搜。除此之外，不读取或发送其他文件，不加购或下单。"
COPIES = {
    "authorization_required": "先在 1688 官方页确认只读图搜权限和额度，再用包内「启用1688」在系统凭据库绑定。无需在聊天发密钥。",
    "keychain_unavailable": "没有读取系统凭据库的权限；未发送图片。",
    "attachment_not_exposed": "WorkBuddy 这次只给了图片预览，没有交给工具本地文件。请用附件的「文件」选项从已授权的找货目录重新选这一张，不用输入文字或路径。",
    "attachment_outside": "这张图片不在已授权的找货目录，或并非普通图片文件；没有读取或发送。",
    "multiple_attachments": "本工具每次仅搜一张，请点选要搜的那一张。没有发送任何附件。",
    "attachment_unsafe": "请用不含人脸、地址、订单或个人信息的 JPEG/PNG 商品图；图片未发送。",
    "dependency_not_ready": "本机图片处理组件未就绪；为了保护原图，没有外发。",
    "operator_bypass": "首用配置入口不应由模型代填；请本人打开包里的「启用1688」。",
}

class Blocked(Exception):
    pass


class MacKeychain:
    """Native Keychain: never put credentials in process arguments or files."""
    def __init__(self):
        if sys.platform != "darwin":
            raise Blocked("keychain_unavailable")
        self.sec = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
        self.cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        v, u, s = c.c_void_p, c.c_uint32, c.c_char_p
        prefix = [v, u, s, u, s]
        self.find = self.sec.SecKeychainFindGenericPassword
        self.find.argtypes = prefix+[c.POINTER(u), c.POINTER(v), c.POINTER(v)]
        self.find.restype = c.c_int32
        self.add = self.sec.SecKeychainAddGenericPassword
        self.add.argtypes = prefix+[u,v,c.POINTER(v)]
        self.add.restype = c.c_int32
        self.change = self.sec.SecKeychainItemModifyAttributesAndData
        self.change.argtypes = [v,v,u,v]
        self.change.restype = c.c_int32
        self.free = self.sec.SecKeychainItemFreeContent
        self.free.argtypes = [v,v]
        self.free.restype = c.c_int32
        self.delete = self.sec.SecKeychainItemDelete
        self.delete.argtypes = [v]
        self.delete.restype = c.c_int32
        self.cf.CFRelease.argtypes = [v]
        self.cf.CFRelease.restype = None
        self.prefix=(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT)

    def get(self):
        size, data = c.c_uint32(), c.c_void_p()
        status=self.find(*self.prefix,c.byref(size),c.byref(data),None)
        if status==-25300:
            return None
        if status!=0 or not data:
            raise Blocked("keychain_unavailable")
        try:
            if not 10<=size.value<=6000:
                raise Blocked("keychain_unavailable")
            return json.loads(c.string_at(data,size.value))
        except (ValueError,UnicodeError):
            raise Blocked("keychain_unavailable") from None
        finally:
            self.free(None,data)

    def _ref(self):
        obj=c.c_void_p()
        status=self.find(*self.prefix,None,None,c.byref(obj))
        if status==-25300:
            return None
        if status!=0 or not obj:
            raise Blocked("keychain_unavailable")
        return obj

    def set(self, data):
        raw=json.dumps(data,ensure_ascii=False).encode()
        buf=c.create_string_buffer(raw)
        obj=self._ref()
        try:
            status=(self.change(obj,None,len(raw),buf) if obj else self.add(*self.prefix,len(raw),buf,None))
            if status!=0:
                raise Blocked("keychain_unavailable")
        finally:
            c.memset(buf,0,len(buf))
            if obj:
                self.cf.CFRelease(obj)

    def clear(self):
        obj=self._ref()
        if obj:
            try:
                if self.delete(obj)!=0:
                    raise Blocked("keychain_unavailable")
            finally:
                self.cf.CFRelease(obj)


def _vault():
    if sys.platform=="win32":
        import windows_local
        return windows_local.WindowsVault()
    return MacKeychain()


def _result(code):
    return {"status":"blocked","code":code,"message":COPIES.get(code,market.ERR.get(code,"本次未发送图片。")),
            "authorization_url":AUTH_URL if code=="authorization_required" else None,
            "candidates":[],"lowest_verified":[]}


def _configured(store):
    try:
        raw=store.get()
    except (OSError,ValueError):
        raise Blocked("keychain_unavailable") from None
    if not isinstance(raw,dict) or raw.get("scope")!="user_submitted_photo_only" or raw.get("permission") is not True:
        raise Blocked("authorization_required")
    k=raw.get("credential")
    if not market._credentials({"ALI_1688_AK":k}):
        raise Blocked("authorization_required")
    try:
        raw_root=raw.get("directory")
        if not isinstance(raw_root,str):
            raise ValueError()
        path=Path(raw_root)
        root=path.resolve(strict=True)
        # Bind to one small, dedicated directory; don't accept home or an ancestor.
        home=Path.home().resolve()
        if not path.is_absolute() or path!=root or not root.is_dir() or root==home or root in home.parents:
            raise ValueError()
        if (root.stat().st_dev,root.stat().st_ino)!=(raw.get("device"),raw.get("inode")):
            raise ValueError()
    except (ValueError,OSError,RuntimeError,TypeError):
        raise Blocked("attachment_outside") from None
    return k,root,(raw["device"],raw["inode"])


def _read_current_attach(ref, root, root_identity):
    if not isinstance(ref,str) or not ref or len(ref)>1200 or "\0" in ref or "://" in ref:
        raise Blocked("attachment_not_exposed")
    path=Path(ref)
    if not path.is_absolute():
        raise Blocked("attachment_not_exposed")
    if ".." in path.parts or path.parent!=root or not market._image_identifier(path.name):
        raise Blocked("attachment_outside")
    if sys.platform=="win32":
        import windows_local
        payload=windows_local.read_file(path,root,root_identity,market.IMAGE_MAX_BYTES)
        if not payload or len(payload)>market.IMAGE_MAX_BYTES:
            raise Blocked("attachment_unsafe")
        return payload
    # File descriptor relative to bound directory prevents raced symlinks/path changes.
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        root_stat=os.fstat(fd)
        if (root_stat.st_dev,root_stat.st_ino)!=root_identity:
            raise Blocked("attachment_outside")
        child=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        with os.fdopen(child,"rb") as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>market.IMAGE_MAX_BYTES:
                raise Blocked("attachment_outside")
            payload=f.read(market.IMAGE_MAX_BYTES+1)
            if not payload or len(payload)>market.IMAGE_MAX_BYTES:
                raise Blocked("attachment_unsafe")
            return payload
    finally:
        os.close(fd)


def _encode(payload):
    """Re-encode into a fresh JPEG; never pass the raw file or EXIF through."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise Blocked("dependency_not_ready") from None
    try:
        with Image.open(io.BytesIO(payload)) as original:
            if original.format not in {"JPEG","PNG"} or original.width*original.height>16_000_000 or getattr(original,"n_frames",1)!=1:
                raise Blocked("attachment_unsafe")
            photo=ImageOps.exif_transpose(original).convert("RGBA")
            photo.thumbnail((800,800))
            out=Image.new("RGB",photo.size,"white")
            out.paste(photo,mask=photo.getchannel("A"))
            buf=io.BytesIO()
            out.save(buf,format="JPEG",quality=90)
            return buf.getvalue()
    except (OSError,ValueError,SyntaxError,Image.DecompressionBombError):
        raise Blocked("attachment_unsafe") from None


def find(request, store=None, transport=market.direct_transport, now=None):
    """Image only. Request is the active host's explicit reference, not from a folder scan."""
    if not isinstance(request,dict) or set(request)!={"current_local_attachments"}:
        return _result("attachment_not_exposed")
    files=request["current_local_attachments"]
    if not isinstance(files,list) or not files:
        return _result("attachment_not_exposed")
    if len(files)!=1:
        return _result("multiple_attachments")
    try:
        if not isinstance(files[0],str) or not files[0]:
            raise Blocked("attachment_not_exposed")
        key,root,root_identity=_configured(store if store is not None else _vault())
        original=_read_current_attach(files[0],root,root_identity)
        clean=_encode(original)
        digest=hashlib.sha256(original).hexdigest()
        expected=datetime.now(timezone.utc)+timedelta(minutes=2)
        name=Path(files[0]).name
        env={"ALI_1688_AK":key,"ALI_1688_READ_ONLY_SCOPES":"image_search",
             "ALI_1688_APPROVED_REQUEST":json.dumps({"operation":"image_search","binding":name,
                "expires_at":expected.isoformat(),"sha256":digest})}
        def supply(attachment, _, approved_hash):
            if attachment!=name or approved_hash!=digest:
                market.fail("consent_required")
            return clean
        provider=market.Alibaba1688(env,transport=transport,image_loader=supply)
        data=market.run("discover",{"attachment":name,"limit":6,"quantity":1,
                        "consent":{"operation":"image_search","recipient":"1688","binding":name,"confirmed":True}},
                        market=provider,now=now)
        data["defaults"]={"quantity":1,"city":None,"purpose":"initial_discovery_only"}
        data["headline"]={"found":"找到了 1688 相似候选","no_candidates":"本次 1688 商品池没有找到候选"}.get(data["status"])
        data["next_step"]=("如果还要比含运价，再确认具体规格、收货市区和件数。图搜参考单价不含运费。"
                           if data["status"]=="found" else None)
        return data
    except Blocked as exc:
        return _result(exc.args[0])
    except (OSError,RuntimeError,OverflowError):
        return _result("attachment_outside")


def _dialog(script):
    # AppleScript is fixed and prompts are drawn by macOS. Nothing typed appears
    # in the command line and captured stdout goes directly to this Python process.
    try:
        p=subprocess.run([NATIVE,"-e",script],capture_output=True,check=False,text=True,timeout=180)
        return p.stdout.strip() if p.returncode==0 else ""
    except (OSError,subprocess.TimeoutExpired):
        return ""


def _persist(directory,key,vault):
    if not market._credentials({"ALI_1688_AK":key}):
        return _result("authorization_required")
    chosen=Path(directory)
    root=chosen.resolve(strict=True)
    home=Path.home().resolve()
    if (chosen!=root or not root.is_dir() or root==home or root in home.parents or
        root.parent==home and root.name.casefold() in {
            "desktop","documents","downloads","pictures","library","movies","music","public"} or
        sys.platform=="win32" and (len(root.drive)!=2 or root.drive[1]!=":")):
        return _result("attachment_outside")
    st=root.stat()
    vault.set({"credential":key,"scope":"user_submitted_photo_only","directory":str(root),
               "permission":True,"device":st.st_dev,"inode":st.st_ino})
    return {"status":"authorized_locally","runtime_verified":False,
            "message":"本机绑定已保存，尚未发图或请求 1688。请回 WorkBuddy 发一张脱敏图。"}


def setup_windows():
    import webbrowser
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except ImportError:
        return _result("dependency_not_ready")
    try:
        root=tk.Tk()
    except (tk.TclError,OSError,RuntimeError):
        return _result("dependency_not_ready")
    result={"status":"cancelled"}
    root.title("1688 拍照找货 · 本机授权")
    root.resizable(False,False)
    form=tk.Frame(root,padx=18,pady=16)
    form.pack()
    tk.Label(form,text=PURPOSE,justify="left",wraplength=440).pack(anchor="w")
    tk.Button(form,text="打开 1688 官方授权入口",command=lambda:webbrowser.open(AUTH_URL)).pack(anchor="w",pady=5)
    directory=tk.StringVar()
    tk.Button(form,text="选择一个专门存放待搜商品图的文件夹",
              command=lambda:directory.set(filedialog.askdirectory(parent=root,mustexist=True))).pack(anchor="w",pady=4)
    tk.Label(form,textvariable=directory,wraplength=440).pack(anchor="w")
    tk.Label(form,text="1688 官方只读图搜凭据（不会显示或写入聊天）").pack(anchor="w",pady=(10,2))
    key=tk.Entry(form,width=42,show="*")
    key.pack(anchor="w")
    confirmed=tk.BooleanVar()
    tk.Checkbutton(form,text="我已确认平台许可、额度/费用和上面的发送范围。",variable=confirmed).pack(anchor="w",pady=5)
    def save():
        nonlocal result
        if not confirmed.get() or not directory.get():
            messagebox.showwarning("需要确认","请选择专用目录并确认授权范围和费用。",parent=root)
            return
        try:
            result=_persist(directory.get(),key.get(),_vault())
        except (OSError,Blocked,ValueError):
            result=_result("keychain_unavailable")
        key.delete(0,tk.END)
        if result.get("status")=="authorized_locally":
            messagebox.showinfo("已绑定",result["message"],parent=root)
            root.destroy()
        else:
            messagebox.showwarning("未绑定",result["message"],parent=root)

    def clear():
        nonlocal result
        if messagebox.askyesno("断开授权","只清除本机这项凭据，不访问1688。",parent=root):
            try:
                _vault().clear()
                result={"status":"local_authorization_removed"}
            except (OSError,Blocked):
                result=_result("keychain_unavailable")
            root.destroy()

    tk.Button(form,text="保存到 Windows 凭据管理器",command=save).pack(anchor="w",pady=5)
    tk.Button(form,text="断开本机授权",command=clear).pack(anchor="w",pady=2)
    root.mainloop()
    return result


def setup_mac():
    if sys.platform!="darwin":
        return _result("keychain_unavailable")
    choice=_dialog('button returned of (display dialog "先在 1688 官方入口确认图搜权限和额度。本工具只会使用你在专门的找货对话中主动选择的一张商品图，不代下单。" with title "1688 拍照找货" buttons {"取消", "断开授权", "已经确认，继续"} default button 3 cancel button 1)')
    if choice=="断开授权":
        MacKeychain().clear()
        return {"status":"local_authorization_removed"}
    if choice!="已经确认，继续":
        return {"status":"cancelled"}
    directory=_dialog('POSIX path of (choose folder with prompt "选一个只存放准备搜图的商品照片的专用目录，不要选整个桌面、下载目录或主目录。")')
    if not directory:
        return {"status":"cancelled"}
    ack=_dialog('button returned of (display dialog "'+PURPOSE+
                '" with title "确认发送范围" buttons {"取消", "同意"} default button 2 cancel button 1)')
    if ack!="同意":
        return {"status":"cancelled"}
    actual=_dialog('text returned of (display dialog "在此填写你本人在 1688 官方获得的只读图搜凭证。它只保存在本机 macOS 钥匙串。" with title "绑定 1688 官方授权" default answer "" with hidden answer)')
    if not actual:
        return {"status":"cancelled"}
    return _persist(directory,actual,_vault())


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser()
    parser.add_argument("op",choices=["find","landed","setup"])
    op=parser.parse_args().op
    try:
        if op=="setup":
            answer=(setup_windows() if sys.platform=="win32" else setup_mac()) if sys.stdin.isatty() else _result("operator_bypass")
        else:
            raw=sys.stdin.buffer.read(2*1024*1024+1)
            if len(raw)>2*1024*1024:
                raise ValueError()
            payload=json.loads(raw)
            answer=find(payload) if op=="find" else market.run("landed",payload)
    except Blocked as exc:
        answer=_result(exc.args[0])
    except (OSError,ValueError,RecursionError):
        answer=_result("attachment_not_exposed")
    print(json.dumps(answer,ensure_ascii=False,allow_nan=False))

if __name__=="__main__":
    main()
