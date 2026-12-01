import os
import sqlite3
from datetime import datetime
from database import DB_PATH

BACKUP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backups')


def ensure_backup_dir():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    return BACKUP_DIR


def create_db_backup(label='manual'):
    """Creates a consistent online SQLite backup using sqlite3.backup()."""
    ensure_backup_dir()
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    safe_label = ''.join(c for c in label if c.isalnum() or c in ('_', '-'))[:20]
    filename = f"pms2_backup_{safe_label}_{ts}.db"
    dest_path = os.path.join(BACKUP_DIR, filename)

    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(dest_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return filename, dest_path


def list_backups():
    ensure_backup_dir()
    items = []
    for fname in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if fname.endswith('.db'):
            fpath = os.path.join(BACKUP_DIR, fname)
            stat = os.stat(fpath)
            items.append({
                'filename': fname,
                'size_kb': round(stat.st_size / 1024.0, 1),
                'created_at': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
            })
    return items


def restore_db_backup(filename):
    """Restores a backup file safely after creating an automatic pre-restore snapshot."""
    ensure_backup_dir()
    safe_name = os.path.basename(filename)
    src_path = os.path.join(BACKUP_DIR, safe_name)
    if not os.path.exists(src_path) or not safe_name.endswith('.db'):
        return False, 'Backup file not found.'

    # Safety snapshot before restore
    create_db_backup('pre_restore')

    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(DB_PATH)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return True, f"Database restored from {safe_name} (pre-restore snapshot saved)."
