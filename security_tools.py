"""Offline operator tools: encrypted backup and signed-release verification.
Requires cryptography; never downloads or executes release artifacts.
"""
import argparse, getpass, hashlib, json, os, re, tempfile
from pathlib import Path
import maintenance

MAGIC=b'SAURES-BACKUP-AESGCM-1\x00'
LIMIT=128*1024*1024

def crypto():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM

def key(password,salt):
    if not isinstance(password,str) or len(password)<16:raise ValueError('Backup passphrase must have at least 16 characters')
    return hashlib.pbkdf2_hmac('sha256',password.encode(),salt,600000,32)

def encrypt_backup(source,out,password):
    AESGCM=crypto()
    if out.exists():raise FileExistsError(out)
    with tempfile.TemporaryDirectory() as td:
        plain=Path(td)/'snapshot.zip'; enc=Path(td)/'encrypted';maintenance.snapshot(source,plain)
        if plain.stat().st_size>LIMIT:raise ValueError('Encrypted archive exceeds 128 MiB limit')
        salt=os.urandom(16);nonce=os.urandom(12);header=MAGIC+salt+nonce
        enc.write_bytes(header+AESGCM(key(password,salt)).encrypt(nonce,plain.read_bytes(),header));maintenance.publish(enc,out)
    return {'encrypted':True,'format':1,'bytes':out.stat().st_size}

def decrypt(archive,out,password):
    AESGCM=crypto()
    from cryptography.exceptions import InvalidTag
    n=len(MAGIC)+28
    if not n+16<=archive.stat().st_size<=n+16+LIMIT:raise ValueError('Invalid encrypted archive size')
    data=archive.read_bytes();header=data[:n]
    if not header.startswith(MAGIC):raise ValueError('Unknown encrypted archive format')
    salt=header[len(MAGIC):len(MAGIC)+16];nonce=header[-12:]
    try:plain=AESGCM(key(password,salt)).decrypt(nonce,data[n:],header)
    except InvalidTag:raise ValueError('Incorrect password or damaged archive') from None
    with out.open('xb') as f:f.write(plain)

def encrypted_verify(archive,password):
    with tempfile.TemporaryDirectory() as td:
        p=Path(td)/'snapshot.zip';decrypt(archive,p,password);return maintenance.verify(p)

def encrypted_restore(archive,target,mode,password):
    with tempfile.TemporaryDirectory() as td:
        p=Path(td)/'snapshot.zip';decrypt(archive,p,password);return maintenance.restore(p,target,mode)

def version(v):
    if not isinstance(v,str) or not re.fullmatch(r'(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})',v):raise ValueError('Expected numeric release version')
    return tuple(map(int,v.split('.')))

def verify_release(manifest,signature,public_key,artifact,current):
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    if manifest.stat().st_size>16384 or signature.stat().st_size!=64 or public_key.stat().st_size>16384:raise ValueError('Invalid release metadata size')
    raw=manifest.read_bytes();pub=load_pem_public_key(public_key.read_bytes())
    if not isinstance(pub,Ed25519PublicKey):raise ValueError('Expected trusted Ed25519 public key')
    try:pub.verify(signature.read_bytes(),raw)
    except InvalidSignature:raise ValueError('Release signature is invalid') from None
    m=json.loads(raw)
    if not isinstance(m,dict) or m.get('product')!='SAURES CRM' or m.get('filename')!=artifact.name or not re.fullmatch(r'[0-9a-f]{64}',str(m.get('sha256',''))):raise ValueError('Invalid release manifest')
    if version(m.get('version'))<=version(current):raise ValueError('Release is not newer than current version')
    if type(m.get('bytes')) is not int or m['bytes']!=artifact.stat().st_size or m['sha256']!=maintenance.digest(artifact):raise ValueError('Artifact checksum or size mismatch')
    return {'verified':True,'version':m['version'],'filename':artifact.name,'executed':False}

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    b=sub.add_parser('backup');b.add_argument('source',type=Path);b.add_argument('output',type=Path)
    v=sub.add_parser('verify');v.add_argument('archive',type=Path)
    r=sub.add_parser('restore');r.add_argument('archive',type=Path);r.add_argument('target',type=Path);r.add_argument('--mode',choices=['demo','local'],required=True)
    u=sub.add_parser('verify-release');u.add_argument('manifest',type=Path);u.add_argument('signature',type=Path);u.add_argument('public_key',type=Path);u.add_argument('artifact',type=Path);u.add_argument('--current',required=True)
    a=p.parse_args()
    try:
        if a.command=='verify-release':result=verify_release(a.manifest,a.signature,a.public_key,a.artifact,a.current)
        else:
            pw=getpass.getpass('Backup passphrase: ')
            if a.command=='backup':
                if pw!=getpass.getpass('Repeat passphrase: '):raise ValueError('Passwords differ')
                result=encrypt_backup(a.source,a.output,pw)
            elif a.command=='verify':result=encrypted_verify(a.archive,pw)
            else:result=encrypted_restore(a.archive,a.target,a.mode,pw)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (ValueError,OSError,ImportError) as e:p.exit(1,f'Error: {e}\n')
if __name__=='__main__':main()
