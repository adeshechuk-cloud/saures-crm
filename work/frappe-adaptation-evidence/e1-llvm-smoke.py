"""Inside the isolated amd64 candidate as frappe: env/bin/python -I -B - < e1-llvm-smoke.py."""
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import socket
import subprocess


LIB = Path("/usr/lib/x86_64-linux-gnu")
LLVM = LIB / "libLLVM.so.19.1"
XML = LIB / "libxml2.so.16.1.4"
MESA = LIB / "libgallium-25.0.7-2+deb13u1.so"
# SHA-256 of the regular ELF files extracted from the archived sid and forky DEBs.
EXPECTED = {
    LLVM: "377da878db1a01a47988169b599587abb3e05f5f9c1ea47e4344729e1f59cb0e",
    XML: "ca6d486506dc1cf19088d54aff6e3ab9ee0bac402b89aebf886ae6b9446c0795",
}
VERSIONS = {"libllvm19": "1:19.1.7-22+b1", "libxml2-16": "2.15.4+dfsg-1+b1",
            "mesa-libgallium": "25.0.7-2+deb13u1"}


def interfaces():
    # getifaddrs also lists secondary addresses and devices without an IP.
    class IfAddrs(c.Structure):
        pass

    ptr = c.POINTER(IfAddrs)
    IfAddrs._fields_ = [("next", ptr), ("name", c.c_char_p), ("flags", c.c_uint),
                       ("addr", c.c_void_p), ("mask", c.c_void_p), ("dest", c.c_void_p), ("data", c.c_void_p)]
    libc = c.CDLL(None)
    first = ptr()
    assert api(libc, "getifaddrs", c.c_int, c.POINTER(ptr))(c.byref(first)) == 0
    entries = []
    try:
        current = first
        while current:
            row = current.contents
            family = c.c_ushort.from_address(row.addr).value if row.addr else None
            address = None
            if family in (socket.AF_INET, socket.AF_INET6):
                offset, size = (4, 4) if family == socket.AF_INET else (8, 16)
                address = socket.inet_ntop(family, c.string_at(row.addr + offset, size))
            entries.append((row.name.decode("ascii"), row.flags, address))
            current = row.next
    finally:
        api(libc, "freeifaddrs", None, ptr)(first)
    return entries


def check_network(entries, routes):
    # Docker may expose dormant kernel tunnels. Only lo may have IFF_UP or an address.
    assert {name for name, flags, _ in entries if flags & 1} == {"lo"}
    assert all(ip is None or (name == "lo" and ip in ("127.0.0.1", "::1")) for name, _, ip in entries)
    assert len(routes) == 1 and routes[0].split()[:2] == ["Iface", "Destination"]


def check_files():
    status = Path("/proc/self/status").read_text()
    assert pwd.getpwuid(os.geteuid()).pw_name == "frappe"
    assert re.search(r"(?m)^NoNewPrivs:\s+1$", status) and re.search(r"(?m)^CapEff:\s+0+$", status)
    check_network(interfaces(), Path("/proc/net/route").read_text().splitlines())
    assert not any(os.environ.get(k) for k in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT"))
    columns = r"${Package}\t${Architecture}\t${db:Status-Status}\t${Version}\n"
    rows = subprocess.check_output(["dpkg-query", "-W", "-f=" + columns], text=True).splitlines()
    found = [row for row in (line.split("\t") for line in rows) if row[0] in {*VERSIONS, "libxml2"}]
    assert sorted(found) == sorted([name, "amd64", "installed", v] for name, v in VERSIONS.items())
    assert not subprocess.check_output(["dpkg", "--audit"])
    assert not list(LIB.glob("libxml2.so.2*"))
    assert "libxml2.so.2" not in subprocess.check_output(["/sbin/ldconfig", "-p"], text=True)
    assert (LIB / "libxml2.so.16").resolve(strict=True) == XML
    for path, expected in EXPECTED.items():
        assert path.resolve(strict=True) == path
        with path.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == expected, path.name
    for path, needed in ((LLVM, {"libxml2.so.16": XML}),
                         (MESA, {LLVM.name: LLVM, "libxml2.so.16": XML})):
        output = subprocess.check_output(["ldd", str(path)], text=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
        assert "not found" not in output and "libxml2.so.2" not in output
        links = re.findall(r"(?m)^\s*(lib(?:LLVM|xml2)\S+) => (/\S+)", output)
        assert len(links) == len(needed)
        assert {name: Path(link).resolve(strict=True) for name, link in links} == needed


def api(handle, name, result, *args):
    fn = getattr(handle, name)
    fn.argtypes, fn.restype = args, result
    return fn


def provider(function):
    class DlInfo(c.Structure):
        _fields_ = [("file", c.c_char_p), ("base", c.c_void_p), ("name", c.c_char_p), ("addr", c.c_void_p)]

    info = DlInfo()
    dladdr = api(c.CDLL(None), "dladdr", c.c_int, c.c_void_p, c.POINTER(DlInfo))
    assert dladdr(c.cast(function, c.c_void_p), c.byref(info)) and info.file
    return Path(os.fsdecode(info.file)).resolve(strict=True)


def check_llvm(lib):
    ptr = c.c_void_p
    version = [c.c_uint() for _ in range(3)]
    api(lib, "LLVMGetVersion", None, *([c.POINTER(c.c_uint)] * 3))(*(c.byref(i) for i in version))
    assert [i.value for i in version] == [19, 1, 7]
    context = api(lib, "LLVMContextCreate", ptr)()
    assert context
    module = api(lib, "LLVMModuleCreateWithNameInContext", ptr, c.c_char_p, ptr)(b"b01", context)
    assert module
    try:
        # Construct and verify typed IR in memory. No JIT or execution of generated code.
        i32 = api(lib, "LLVMInt32TypeInContext", ptr, ptr)(context)
        value = api(lib, "LLVMConstInt", ptr, ptr, c.c_ulonglong, c.c_int)(i32, 42, 0)
        item = api(lib, "LLVMAddGlobal", ptr, ptr, ptr, c.c_char_p)(module, i32, b"answer")
        api(lib, "LLVMSetInitializer", None, ptr, ptr)(item, value)
        assert api(lib, "LLVMVerifyModule", c.c_int, ptr, c.c_int, ptr)(module, 2, None) == 0
        ir = api(lib, "LLVMPrintModuleToString", ptr, ptr)(module)
        assert ir
        try:
            assert b"@answer = global i32 42" in c.string_at(ir).splitlines()
        finally:
            api(lib, "LLVMDisposeMessage", None, ptr)(ir)
    finally:
        api(lib, "LLVMDisposeModule", None, ptr)(module)
        api(lib, "LLVMContextDispose", None, ptr)(context)


def check_xml(lib):
    ptr = c.c_void_p
    reader = api(lib, "xmlReaderForMemory", ptr, c.c_char_p, c.c_int, c.c_char_p, c.c_char_p, c.c_int)
    advance = api(lib, "xmlTextReaderRead", c.c_int, ptr)
    kind = api(lib, "xmlTextReaderNodeType", c.c_int, ptr)
    value = api(lib, "xmlTextReaderConstValue", c.c_char_p, ptr)
    for data, valid in (("<test>Проверка &amp; B01</test>".encode(), True), (b"<test>", False)):
        # NOERROR, NOWARNING, NONET, NO_XXE. Only constant in-memory fixtures.
        handle = reader(data, len(data), None, b"UTF-8", 32 | 64 | 2048 | (1 << 23))
        assert handle
        try:
            if valid:
                assert advance(handle) == 1 and kind(handle) == 1
                assert advance(handle) == 1 and kind(handle) == 3
                assert value(handle) == "Проверка & B01".encode()
                assert advance(handle) == 1 and kind(handle) == 15 and advance(handle) == 0
            else:
                status = advance(handle)
                if status == 1:  # A streaming reader may emit the opening element first.
                    status = advance(handle)
                assert status == -1
        finally:
            api(lib, "xmlFreeTextReader", None, ptr)(handle)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    check_files()
    # Load only the original Mesa consumer. Resolve the functions through its actual dependencies.
    mesa = c.CDLL(str(MESA), mode=os.RTLD_NOW | os.RTLD_LOCAL)
    llvm, xml = provider(mesa.LLVMContextCreate), provider(mesa.xmlReaderForMemory)
    assert (llvm, xml) == (LLVM, XML)
    check_llvm(mesa)
    check_xml(mesa)
    print(json.dumps(dict(packages=VERSIONS, consumer=MESA.name, loaded=[str(llvm), str(xml)],
                          sha256={path.name: digest for path, digest in EXPECTED.items()},
                          ir_verified=True, xml_utf8=True, xml_invalid_rejected=True)))
