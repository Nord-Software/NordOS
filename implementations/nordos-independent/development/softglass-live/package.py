#!/usr/bin/env python3
"""Assemble a live ISO from a fresh, never-used Forge desktop with both Btrfs volumes."""
import errno
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

VM=Path(os.environ["VM"]).resolve(strict=True)
F=Path(os.environ["F"])
P=Path(os.environ["P"])
HERE=Path(__file__).resolve().parent
ISO=P/"NordOS-SoftGlass-Live-x86_64.iso"
BUILD=Path(os.environ["LIVE_BUILD"]).resolve(strict=True)
if ISO.exists():
    raise FileExistsError(ISO)
revision = next((line.partition(' ')[2] for line in (VM/'build-info.txt').read_text().splitlines()
                 if line.startswith('NordOS ')), '')
if not re.fullmatch('[a-f0-9]{40}', revision):
    raise ValueError('Invalid staged NordOS revision')

def run(*args,**kwargs):
    return subprocess.run(args,check=True,**kwargs)

def debug(command,write=False):
    r=run("debugfs",*(["-w"] if write else []),"-R",command,"system.raw",cwd=stage,capture_output=True,text=True)
    if len(r.stderr.splitlines())>1:
        raise RuntimeError(command+" "+r.stderr)
    return r.stdout

def install_demo():
    # Keep the source VM immutable. Every modification goes into the copy.
    def put(src, dest, mode='0644', replace=False):
        payload = stage/'payload'
        shutil.copyfile(src, payload)
        if replace:
            debug('rm '+dest, True)
        debug('write payload '+dest, True)
        for key, value in [('mode','0100'+mode[-3:]), ('uid','0'), ('gid','0')]:
            debug('set_inode_field '+dest+' '+key+' '+value, True)
        if not re.search(r'\bSize:\s+'+str(payload.stat().st_size)+r'\b', debug('stat '+dest)):
            raise RuntimeError('Size mismatch for '+dest)

    live='/usr/share/nord-live/'
    debug('mkdir '+live.rstrip('/'), True)
    put(BUILD/'cbuild/nord-wayland','/usr/bin/nord-wayland','0755',True)
    put(HERE.parent/'nord-isolated-session.py','/usr/libexec/nord-isolated-session.py','0755',True)
    put(HERE/'desktop-session','/usr/libexec/nord-development-desktop','0700',True)
    put(BUILD/'shell/nord-shell',live+'nord-shell','0755')
    put(BUILD/'gallery/nord-toolkit-gallery',live+'nord-toolkit-gallery','0755')
    for name in ['lock.conf','appearance.conf']:
        put(HERE/name,live+name)
    for name in ['mountain']+list('01234567'):
        put(BUILD/'landscape'/(name+'.png'),live+name+'.png')
    passwd = debug('cat /etc/passwd')
    accounts = [row.split(':')[0] for row in passwd.splitlines()
                if 1000 <= int(row.split(':')[2]) < 60000]
    if accounts != ['nordtest']:
        raise ValueError('Unexpected interactive accounts')
    guest = passwd.replace('nordtest:x:1000:1000::','nordtest:x:1000:1000:Nord Guest:')
    (stage/'passwd').write_text(guest)
    put(stage/'passwd','/etc/passwd','0644',True)

def sanitize():
    # Operate on the extracted, disposable system image only.
    shadow=debug("cat /etc/shadow")
    lines=shadow.splitlines(keepends=True)
    users=[row.split(':')[0] for row in lines]
    if users.count('root')!=1 or 'nordtest' not in users:
        raise ValueError('Unexpected development accounts')
    for index,row in enumerate(lines):
        fields=row.split(':')
        if fields[0]=='root':
            fields[1]='!'
            lines[index]=':'.join(fields)
        elif not fields[1].startswith(('!','*')):
            raise ValueError('Unexpected unlocked account: '+fields[0])
    (stage/'locked').write_text(''.join(lines))
    debug('rm /etc/shadow',True)
    debug('write locked /etc/shadow',True)
    debug('set_inode_field /etc/shadow mode 0100600',True)
    debug('set_inode_field /etc/shadow uid 0',True)
    debug('set_inode_field /etc/shadow gid 0',True)
    if debug("cat /etc/shadow")!=''.join(lines):
        raise ValueError("Could not lock interactive logins")
    identifier=debug('cat /etc/machine-id').strip()
    if not re.fullmatch('[a-f0-9]{32}',identifier):
        raise ValueError("Unexpected machine ID")
    journal='/var/log/journal/'+identifier
    for row in debug('ls -p '+journal).splitlines():
        if not row: continue
        name=row.split('/')[5]
        if name in ('.','..'):continue
        if not re.fullmatch('[A-Za-z0-9.@_~-]+',name):raise ValueError('Unexpected journal entry')
        debug('rm '+journal+'/'+name,True)
    debug('rmdir '+journal,True)
    debug('truncate /etc/machine-id 0',True)
    debug('set_inode_field /etc/machine-id size 0',True)
    if debug('cat /etc/machine-id'):raise ValueError("Machine ID still populated")
    if '/random-seed/' in debug('ls -p /var/lib/systemd'):
        debug('rm /var/lib/systemd/random-seed',True)
    if any('/'+name+'/' in debug('ls -p /root/.ssh') for name in ['authorized_keys','id_ed25519','id_rsa']):
        raise ValueError("Unexpected SSH credentials")
    run('e2fsck','-fn','system.raw',cwd=stage)

def sparse(disk,out):
    out.mkdir(parents=True)
    size=disk.stat().st_size
    (out/'size').write_text(str(size)+'\n')
    total=offset=0
    with disk.open('rb', buffering=0) as f:
        while offset<size:
            try:
                begin=os.lseek(f.fileno(),offset,os.SEEK_DATA)
            except OSError as e:
                if e.errno!=errno.ENXIO:raise
                break
            offset=os.lseek(f.fileno(),begin,os.SEEK_HOLE)
            length=offset-begin
            total+=length
            if total>768*1024**2: raise ValueError("Live disk must be a sparse, fresh image")
            f.seek(begin)
            with (out/('part-'+str(begin))).open('wb') as w:
                while length>0:
                    data=f.read(min(length,1024**2))
                    if not data:raise EOFError('Incomplete live disk')
                    w.write(data)
                    length-=len(data)
    print(disk.name, 'packed extent bytes',total,flush=True)

os.umask(0o022)
with tempfile.TemporaryDirectory(dir=P) as tmp:
    stage=Path(tmp)
    init=stage/'ram'
    iso=stage/'iso'
    for name in ['bin','lib','dev','live','system']:
        (init/name).mkdir(parents=True)
    (init/'lib64').symlink_to('lib')
    (iso/'boot/grub').mkdir(parents=True)
    run("qemu-img","convert","-f","qcow2","-O","raw","-S","64k",VM/"nordos.qcow2",stage/'system.raw')
    install_demo()
    sanitize()
    for i,disk in enumerate((stage/'system.raw',VM/'application-space.raw',VM/'user-space.raw')):
        sparse(disk,init/'images'/str(i))
    for library in ['lib64/ld-linux-x86-64.so.2','lib/libpam.so.0','lib/libpam_misc.so.0','lib/libresolv.so.2','lib/libc.so.6','bin/busybox']:
        shutil.copyfile(F/'target'/library,init/library)
        (init/library).chmod(0o755)
    for app in 'sh cat dd ln losetup mount rm switch_root truncate'.split():
        (init/'bin'/app).symlink_to('busybox')
    shutil.copyfile(HERE/'init',init/'init')
    (init/'init').chmod(0o755)
    run('bash','-euo','pipefail','-c','find . -print0 | LC_ALL=C sort -z | cpio --null --reproducible -o -H newc --owner=0:0 | zstd -q -8 -T4 -o "$1"','pack',iso/'boot/nord-live.zst',cwd=init)
    shutil.copyfile(VM/'kernel',iso/'boot/nord-kernel')
    shutil.copyfile(HERE/'grub.cfg',iso/'boot/grub/grub.cfg')
    (iso/'README.txt').write_text('NordOS Independent Developer Preview | x86-64 | '+debug('cat /usr/lib/os-release').splitlines()[0]+'\nBase '+revision+' + SoftGlass Live preview\nUse QEMU with VirtIO VGA, 4 GiB RAM, and 4 virtual CPUs. Boot from CD.\nOpen Toolkit Gallery from the Dock and select Wallpaper. Unlock Nord Guest with password. This live session resets on reboot.\nNo installation or virtual hard drive is needed.\n')
    run("grub2-mkrescue","-o",stage/"live.iso",iso,"-volid","NORDOS_LIVE")
    os.replace(stage/'live.iso',ISO)
with ISO.open('rb') as f: print(hashlib.file_digest(f,"sha256").hexdigest(),ISO)
