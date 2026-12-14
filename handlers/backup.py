"""
handlers/backup.py - Command handler untuk backup database secara manual bagi Admin.
"""
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from datetime import datetime
from telegram import Update
from telegram.ext import ContextTypes
from middleware.auth import require_admin
from database.db import DB_PATH

def _create_sqlite_backup(source_path, output_dir, prefix):
    """Create a private, standalone snapshot including committed WAL pages."""
    with tempfile.NamedTemporaryFile(dir=output_dir, prefix=prefix, suffix=".db", delete=False) as temp:
        backup_path = temp.name

    source_uri = Path(source_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source_uri, uri=True)) as source:
        with closing(sqlite3.connect(backup_path)) as destination:
            source.backup(destination)
            destination.execute("PRAGMA journal_mode=DELETE")
            if destination.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise sqlite3.DatabaseError("SQLite backup failed its integrity check")
    return backup_path


async def cmd_backup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Mengirimkan salinan file database.db kepada admin secara privat."""
    if not await require_admin(update, context):
        return

    chat = update.effective_chat
    if chat is None or chat.type != "private":
        feedback = "Jalankan /backup lewat chat pribadi dengan bot agar data tetap privat."
        if update.callback_query:
            await update.callback_query.answer(feedback, show_alert=True)
        elif update.effective_message:
            await update.effective_message.reply_text(feedback)
        return

    chat_id = update.effective_user.id
    if update.callback_query:
        query = update.callback_query
        try:
            await query.answer("Mempersiapkan backup database...")
        except Exception:
            pass

    # Kirim status awal
    status_msg = await context.bot.send_message(
        chat_id=chat_id,
        text="Sedang mempersiapkan backup database..."
    )

    try:
        # Nama file backup unik dengan timestamp
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filename = f"backup_database_{timestamp}.db"
        
        # Snapshot SQLite mencakup transaksi yang sudah commit di WAL.
        import asyncio
        backup_path = await asyncio.to_thread(
            _create_sqlite_backup, DB_PATH, os.path.dirname(DB_PATH), f"backup_database_{timestamp}_"
        )

        # Kirim dokumen database ke ID chat admin secara aman
        with open(backup_path, "rb") as f:
            await context.bot.send_document(
                chat_id=chat_id,
                document=f,
                filename=backup_filename,
                caption=(
                    f"<b>[ BACKUP DATABASE ]</b>\n"
                    f"<blockquote>Berhasil membuat backup database.\n"
                    f"Waktu: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} WIB</blockquote>"
                ),
                parse_mode="HTML"
            )
            
        # Hapus file temporary backup secara async
        if os.path.exists(backup_path):
            import asyncio
            await asyncio.to_thread(os.remove, backup_path)
            
        # Hapus status pesan awal
        await status_msg.delete()

    except Exception as e:
        import logging
        logging.getLogger(__name__).error("Gagal melakukan backup database: %s", e)
        await status_msg.edit_text(
            f"Gagal melakukan backup database: {str(e)}"
        )
