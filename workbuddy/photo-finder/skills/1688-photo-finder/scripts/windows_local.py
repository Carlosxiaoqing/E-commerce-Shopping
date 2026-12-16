"""Use documented Windows desktop Credential Manager and file-handle checks."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import stat

NAME="com.carlosxiaoqing.workbuddy.1688-photo"
CRED_TYPE_GENERIC=1
CRED_PERSIST_LOCAL_MACHINE=2


class Credential(c.Structure):
    _fields_=[("Flags",w.DWORD),("Type",w.DWORD),("TargetName",w.LPWSTR),("Comment",w.LPWSTR),
              ("LastWritten",w.FILETIME),("CredentialBlobSize",w.DWORD),
              ("CredentialBlob",c.POINTER(c.c_ubyte)),("Persist",w.DWORD),("AttributeCount",w.DWORD),
              ("Attributes",c.c_void_p),("TargetAlias",w.LPWSTR),("UserName",w.LPWSTR)]


class WindowsVault:
    def __init__(self):
        lib=c.WinDLL("advapi32",use_last_error=True)
        self.read=lib.CredReadW
        self.read.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,c.POINTER(c.POINTER(Credential))]
        self.read.restype=w.BOOL
        self.write=lib.CredWriteW
        self.write.argtypes=[c.POINTER(Credential),w.DWORD]
        self.write.restype=w.BOOL
        self.free=lib.CredFree
        self.free.argtypes=[c.c_void_p]
        self.free.restype=None
        self.delete=lib.CredDeleteW
        self.delete.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD]
        self.delete.restype=w.BOOL

    def get(self):
        ref=c.POINTER(Credential)()
        if not self.read(NAME,CRED_TYPE_GENERIC,0,c.byref(ref)):
            if c.get_last_error()==1168:
                return None
            raise OSError(c.get_last_error(),"Credential Manager unavailable")
        try:
            data=ref.contents
            if not 0<data.CredentialBlobSize<=2560:
                raise OSError("Credential blob size invalid")
            return json.loads(c.string_at(data.CredentialBlob,data.CredentialBlobSize))
        finally:
            self.free(ref)

    def set(self,value):
        raw=json.dumps(value,ensure_ascii=False).encode()
        if not 0<len(raw)<=2560:
            raise OSError("Credential blob size invalid")
        blob=(c.c_ubyte*len(raw)).from_buffer_copy(raw)
        item=Credential()
        item.Type=CRED_TYPE_GENERIC
        item.TargetName=NAME
        item.CredentialBlob=blob
        item.CredentialBlobSize=len(raw)
        item.Persist=CRED_PERSIST_LOCAL_MACHINE
        item.UserName="1688-read-only-photo"
        try:
            if not self.write(c.byref(item),0):
                raise OSError(c.get_last_error(),"Credential Manager unavailable")
        finally:
            c.memset(blob,0,len(raw))

    def clear(self):
        if not self.delete(NAME,CRED_TYPE_GENERIC,0) and c.get_last_error()!=1168:
            raise OSError(c.get_last_error(),"Credential Manager unavailable")


def read_file(path, expected_root, device_inode, limit):
    """Read only the verified local drive file; reject junctions, special files and traversal."""
    import msvcrt
    if len(path.drive)!=2 or path.drive[1]!=":" or path.is_reserved():
        raise OSError("Not a local drive file")
    if getattr(path.lstat(),"st_file_attributes",0)&0x400: # FILE_ATTRIBUTE_REPARSE_POINT
        raise OSError("Reparse point")
    kernel=c.WinDLL("kernel32.dll",use_last_error=True)
    opening=kernel.CreateFileW
    opening.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,c.c_void_p,w.DWORD,w.DWORD,w.HANDLE]
    opening.restype=w.HANDLE
    resolve=kernel.GetFinalPathNameByHandleW
    resolve.argtypes=[w.HANDLE,w.LPWSTR,w.DWORD,w.DWORD]
    resolve.restype=w.DWORD
    close=kernel.CloseHandle
    close.argtypes=[w.HANDLE]
    close.restype=w.BOOL
    h=opening(str(path),0x80000000,1,None,3,0x00200000,None) # read; existing; no reparse traversal at leaf
    if h is None or h==c.c_void_p(-1).value:
        raise OSError(c.get_last_error(),"Cannot read selected file")
    try:
        buf=c.create_unicode_buffer(32768)
        n=resolve(h,buf,len(buf),0)
        prefix="\\\\?\\"
        if not 0<n<len(buf) or not buf.value.startswith(prefix) or Path(buf.value[len(prefix):])!=path:
            raise OSError("File handle resolves outside exact attachment")
        st=expected_root.stat()
        if (st.st_dev,st.st_ino)!=device_inode:
            raise OSError("Authorized folder has changed")
        fd=msvcrt.open_osfhandle(h,os.O_RDONLY|os.O_BINARY)
        h=None # ownership transferred
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>limit:
                raise OSError("Selected attachment is not a regular bounded file")
            return f.read(limit+1)
    finally:
        if h is not None:
            close(h)
