"""Generate private staging nginx config. Output paths must already exist."""
import argparse, ipaddress, re
from pathlib import Path

def render(bind,dns,tls_port,backend_port,cert,key):
    addr=ipaddress.IPv4Address(bind)
    if not (addr.is_loopback or any(addr in ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))):raise ValueError('Use loopback or a private IPv4/VPN interface')
    if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',dns) or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',x) for x in dns.split('.')):raise ValueError('Invalid DNS name')
    if not all(type(p) is int and 1<=p<=65535 for p in (tls_port,backend_port)):raise ValueError('Invalid ports')
    if addr.is_loopback and tls_port==backend_port:raise ValueError('Ports must differ')
    def path(v):
        x=str(Path(v).resolve(strict=True))
        if any(ch in x for ch in '"\\$;{}\r\n') or not Path(x).is_file():raise ValueError('Invalid certificate path')
        return x
    params={'BIND':str(addr),'DNS':dns,'TLS_PORT':str(tls_port),'BACKEND_PORT':str(backend_port),'CERT':path(cert),'KEY':path(key)}
    text=Path(__file__).with_name('nginx-staging.conf.template').read_text()
    for k,v in params.items():text=text.replace('@'+k+'@',v)
    return text
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--bind',default='127.0.0.1');p.add_argument('--dns',required=True);p.add_argument('--tls-port',type=int,default=8443);p.add_argument('--backend-port',type=int,default=8765);p.add_argument('--cert',required=True);p.add_argument('--key',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();a.output.write_text(render(a.bind,a.dns,a.tls_port,a.backend_port,a.cert,a.key),encoding='utf-8')
