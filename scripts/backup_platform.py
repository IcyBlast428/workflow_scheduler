"""Stopped-scheduler platform backup using the matching vendor dump utility.

Passwords are never command arguments. Configure tool authentication beforehand.
--container is only a convenience for the dedicated local PostgreSQL test image.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def bundle(data, tasks, output, database, schema, user, host='127.0.0.1',port=5432,tool='pg_dump',container=None,releases=None):
    if __package__:
        from .backup_files import add_task_storage
        from .backup_bootstrap import collect, write, receipt_plan
    else:
        from backup_files import add_task_storage
        from backup_bootstrap import collect, write, receipt_plan
    import fcntl
    data,tasks,output=map(lambda value:Path(value).resolve(),(data,tasks,output))
    if not data.is_dir() or not tasks.is_dir() or output.exists() or data in output.parents or tasks in output.parents:
        raise ValueError('需要有效数据/任务目录，以及位于这两个目录之外的新备份文件。')
    output.parent.mkdir(parents=True,exist_ok=True)
    # 与调度器共用租约，拒绝调度仍运行时备份；调用方仍须按流程停止整个服务。
    with (data/'.scheduler.lock').open('a') as lease:
        fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bootstrap_files, bootstrap_manifest = collect(data)
        receipt, receipt_config = receipt_plan(bootstrap_files, bootstrap_manifest,
            database=database, schema=schema, host=host, port=port, container=container)
        with tempfile.TemporaryDirectory() as temporary:
            dump=Path(temporary)/'database.dump'
            if container:
                if tool!='pg_dump':
                    raise ValueError('容器模式仅用于 PostgreSQL 本地测试。')
                with dump.open('xb') as target:
                    subprocess.run(['docker','exec',container,'pg_dump','-U',user,'-F','c','-n',schema,database],stdout=target,check=True)
            else:
                subprocess.run([tool,'-h',host,'-p',str(port),'-U',user,'-F','c','-n',schema,'-f',str(dump),database],check=True)
            digest=hashlib.sha256()
            with dump.open('rb') as source:
                for block in iter(lambda:source.read(1024*1024),b''):
                    digest.update(block)
            # Reserve with restrictive permissions and refuse all overwrites.
            descriptor=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(descriptor,'wb') as target,zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(dump,'database.dump')
                write(archive, bootstrap_files)
                receipts = data/'nacos-reconciliation'
                if not receipts.is_symlink():
                    for path in receipts.glob('*.enc'):
                        if path.is_file() and not path.is_symlink():
                            archive.write(path,'data/'+path.relative_to(data).as_posix())
                for name in ('executions','audit-spool'):
                    for path in (data/name).rglob('*'):
                        if path.is_file() and not path.is_symlink():
                            archive.write(path,'data/'+path.relative_to(data).as_posix())
                for path in tasks.rglob('*'):
                    relative=path.relative_to(tasks)
                    if path.is_file() and not path.is_symlink() and not any(part in ('.venv','__pycache__','.git','.wfs-secrets') or part.startswith('.env') for part in relative.parts):
                        archive.write(path,'jobs/'+relative.as_posix())
                add_task_storage(archive, data, releases, output)
                archive.writestr('manifest.json',json.dumps({'format':'wfs-platform-1','database':database,'schema':schema,
                    'dump_tool':tool,'dump_endpoint':({'mode':'container','container':container} if container else {'mode':'network','host':host,'port':port}),'created_at':dt.datetime.now().isoformat(' '),'dump_sha256':digest.hexdigest(),
                    'backup_receipt':receipt,'database_contains_encrypted_business_credentials':True,'platform_configuration':bootstrap_manifest,'encryption_keys_included':False,'restore_target':'new database only'},indent=2))
    # 归档关闭后才登记回执；只使用已核对导出目标的冻结配置，不重新解析待生效配置。
    from scripts.backup_receipt import record
    if receipt['write_requested']:
        record(data,output, config_override=receipt_config)
    return output


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for option in ('data','tasks','output','database','schema','user'):
        parser.add_argument('--'+option,required=True)
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=5432)
    parser.add_argument('--tool',default='pg_dump')
    parser.add_argument('--container')
    parser.add_argument('--releases', help='Custom WFS_TASK_RELEASE_DIR, if configured')
    args=parser.parse_args()
    print(bundle(**vars(args)))
