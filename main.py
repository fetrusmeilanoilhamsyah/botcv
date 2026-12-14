"""
main.py - Entry point DiBot CV FEE
"""
import logging
import asyncio
import os
import time
import threading
from asyncio import Semaphore
from collections import defaultdict
from logging.handlers import RotatingFileHandler

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
    Defaults,
)

from config import (
    BOT_TOKEN,
    ERROR_ALERT_COOLDOWN,
    JOB_CLEANUP_SESSION_INTERVAL,
    JOB_EXPIRE_VIP_INTERVAL,
    JOB_NOTIFY_EXPIRY_INTERVAL,
    JOB_CLEANUP_DISK_INTERVAL,
    SESSION_STUCK_TIMEOUT,
    HEALTH_PORT,       # FIX: import dari config agar konsisten
    LOCAL_BOT_API_PORT,
    MANUAL_QRIS_EXPIRE_MINUTES,
)
from database import db
from database.db_async import adb

# ── Handlers ──────────────────────────────────────────────────────────────────
from handlers.start import cmd_start, handle_back_to_start
from handlers.reset import cmd_reset, handle_reset_callback
from handlers.referral import cmd_referral, handle_redeem_points
from handlers.daftar import cmd_daftar
from handlers.stat import cmd_stat
from handlers.akun import cmd_akun
from handlers.addvip import cmd_addvip, cmd_delvip
from handlers.redeem import (
    REDEEM_STATE, handle_redeem_callback, handle_redeem_text,
    cmd_addpromo, cmd_delpromo, cmd_listpromo
)
from handlers.broadcast import cmd_broadcast, handle_broadcast_msg, cmd_stop_broadcast, STATE as BROADCAST_STATE
from handlers.media_broadcast import cmd_media_broadcast, handle_broadcast_media, STATE as MEDIA_BROADCAST_STATE
from handlers.new_member import cmd_newmember, handle_newmember_id, STATE as NEWMEMBER_STATE
from handlers.del_member import cmd_delmember, handle_delmember_id, STATE as DELMEMBER_STATE
from handlers.admin_navy import cmd_admin, handle_admin_navy, handle_show_admin_help_callback, STATES as AN_STATES
from handlers.merge import (
    cmd_merge, handle_merge_file, handle_merge_done, handle_merge_naming,
    handle_show_merge_help_callback,
    STATE as MERGE_STATE, STATE_NAMING as MERGE_NAMING,
)
from handlers.vcftotxt import (
    cmd_vcftotxt, handle_vcftotxt_file, handle_vcftotxt_done, handle_vcftotxt_naming,
    handle_show_vcftotxt_help_callback,
    STATE as VCF2TXT_STATE, STATE_NAMING as VCF2TXT_NAMING,
    STATE_DELIVERY as VCF2TXT_DELIVERY, STATE_PROCESSING as VCF2TXT_PROCESSING,
    handle_v2t_delivery_callback, handle_v2t_delivery_text,
)
from handlers.count import (
    cmd_count, handle_count_file, handle_count_done, handle_show_count_help_callback, STATE as COUNT_STATE,
)
from handlers.xlsxtotxt import (
    cmd_xlsxtotxt, handle_xlsxtotxt_file, handle_xlsxtotxt_done,
    handle_show_xlsxtotxt_help_callback,
    STATE as XLSX2TXT_STATE,
)
from handlers.pecahvcf import (
    cmd_pecahvcf, handle_pecahvcf_per_file, handle_pecahvcf_file,
    handle_pecahvcf_done, handle_show_pecahvcf_help_callback,
    handle_pecahvcf_delivery_callback, handle_pecahvcf_delivery_text,
    S0 as PECAH_S0, S1 as PECAH_S1, S2 as PECAH_S2, S3 as PECAH_S3,
)
from handlers.pecahtxt import (
    cmd_pecahtxt, handle_pecahtxt_per_file, handle_pecahtxt_file,
    handle_pecahtxt_done, handle_show_pecahtxt_help_callback,
    handle_pecahtxt_delivery_callback, handle_pecahtxt_delivery_text,
    S0 as PECAHTXT_S0, S1 as PECAHTXT_S1, S2 as PECAHTXT_S2, S3 as PECAHTXT_S3,
)
from handlers.rename import (
    cmd_rename, handle_rename_file,
    handle_show_rename_help_callback,
    handle_rename_done,
    handle_rename_contact_name,
    handle_rename_file_name,
    handle_rename_start_num,
    handle_rename_numstyle_callback,
    handle_rename_delivery_callback,
    S0 as RENAME_S0,
    S1 as RENAME_S1,
    S2 as RENAME_S2,
    S3 as RENAME_S3,
    S4 as RENAME_S4,
    S5 as RENAME_S5,
)
from handlers.duplikat import (
    cmd_duplikat, handle_duplikat_file, handle_show_duplikat_help_callback,
    STATE as DUPLICAT_STATE,
    handle_duplikat_done,
)
from handlers.walink import (
    cmd_walink, handle_walink_file, handle_walink_msg,
    handle_show_walink_help_callback,
    S0 as WALINK_S0, S1 as WALINK_S1,
)
from handlers.walinkweb import (
    cmd_walinkweb, handle_walinkweb_file, handle_walinkweb_msg,
    handle_show_walinkweb_help_callback,
    S0 as WALINKWEB_S0, S1 as WALINKWEB_S1,
)
from handlers.cleanup import (
    cmd_cleanup, handle_cleanup_file, handle_show_cleanup_help_callback,
    STATE as CLEANUP_STATE,
    handle_cleanup_done,
)
from handlers.txttovcf import (
    cmd_txttovcf,
    handle_ttv_contact_name, handle_ttv_per_file, handle_ttv_file_name,
    handle_ttv_awalan, handle_ttv_file, handle_ttv_done,
    handle_show_txttovcf_help_callback, handle_ttv_style_callback,
    handle_ttv_delivery_callback, handle_ttv_delivery_text,
    handle_ttv_numstyle_callback,
    S0, S1, S2, S3, S4, S5, S6,
)
from handlers.xlsxtovcf import (
    cmd_xlsxtovcf,
    handle_xtv_contact_name, handle_xtv_per_file, handle_xtv_file_name,
    handle_xtv_awalan, handle_xtv_file, handle_xtv_done,
    handle_show_xlsxtovcf_help_callback, handle_xtv_style_callback,
    handle_xtv_delivery_callback, handle_xtv_delivery_text,
    handle_xtv_numstyle_callback,
    S0 as XTV_S0, S1 as XTV_S1, S2 as XTV_S2, S3 as XTV_S3, S4 as XTV_S4, S5 as XTV_S5, S6 as XTV_S6,
)
from handlers.vcfsimple import (
    cmd_vcfsimple,
    handle_vs_file, handle_vs_done,
    handle_show_vcfsimple_help_callback,
    VS_WAIT_FILE, VS_COLLECTING,
)
from handlers.backup import cmd_backup
from handlers.manual import (
    cmd_manual,
    handle_manual_text,
    handle_manual_format_callback,
    handle_manual_contact_name,
    handle_manual_file_name,
    handle_show_manual_help_callback,
    S_WAIT_TEXT,
    S_WAIT_FORMAT,
    S_WAIT_CONTACTNAME,
    S_WAIT_FILENAME,
)
from handlers.addnum import (
    cmd_addnum,
    handle_addnum_file,
    handle_addnum_numbers_text,
    handle_addnum_numbers_done_callback,
    handle_addnum_label_callback,
    handle_addnum_label_text,
    handle_addnum_done,
    handle_show_addnum_help_callback,
    S0 as ADDNUM_S0,
    S1 as ADDNUM_S1,
    S2 as ADDNUM_S2,
)

# ── VIP handler (QRIS Manual Dinamis + Pakasir auto-fallback) ─────────────────
VIP_PAKASIR_MODE = False
try:
    from handlers.vip_pakasir import (
        cmd_vip,
        cmd_pending_vip,
        cmd_chatid,
        handle_buy_vip,
        handle_check_payment,
        handle_cancel_payment,
        handle_vip_history,
        handle_confirm_paid,
        handle_admin_approve_payment,
        handle_admin_reject_payment,
    )
    VIP_PAKASIR_MODE = True
except ImportError as e:
    from handlers.vip import cmd_vip  # noqa: F811
    print(f"VIP QRIS tidak tersedia, fallback ke handler manual: {e}")

# ── Logging ───────────────────────────────────────────────────────────────────
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    level=logging.INFO,
    handlers=[
        RotatingFileHandler("logs/bot.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# ── Rate limiting ─────────────────────────────────────────────────────────────
from config import (
    GLOBAL_MAX_CONCURRENT,
    GLOBAL_MAX_CONCURRENT_FILE,
    USER_CLICK_COOLDOWN,
)

MAX_CONCURRENT_PER_USER = 3
user_semaphores      = defaultdict(lambda: Semaphore(MAX_CONCURRENT_PER_USER))

global_semaphore      = Semaphore(16)   # turun dari 32 → 16 (hemat RAM VPS 2GB)
global_light_semaphore = Semaphore(32)  # turun dari 128 → 32 (navigasi ringan)

_user_last_click: dict = {}
_user_last_active: dict = {}
_error_last_sent: dict = {}
_job_locks = {}

def get_job_lock(name: str) -> asyncio.Lock:
    return _job_locks.setdefault(name, asyncio.Lock())

_start_time = time.time()


async def check_maintenance_and_block(update: Update, context) -> bool:
    """Return True if blocked (under maintenance and user is not admin)"""
    if not update or not update.effective_user:
        return False
    user_id = update.effective_user.id
    
    from database.db import is_maintenance_mode
    from config import ADMIN_IDS
    if is_maintenance_mode() and user_id not in ADMIN_IDS:
        msg_text = (
            "<b>[ PEMELIHARAAN SISTEM ]</b>\n\n"
            "<blockquote>Sistem saat ini sedang dalam pemeliharaan berkala untuk meningkatkan performa dan stabilitas.\n\n"
            "Mohon maaf atas ketidaknyamanannya, silakan coba beberapa saat lagi.</blockquote>"
        )
        if update.callback_query:
            try:
                await update.callback_query.answer(
                    text="Sistem sedang pemeliharaan berkala. Mohon tunggu.", 
                    show_alert=True
                )
            except Exception:
                pass
            try:
                await update.callback_query.edit_message_text(
                    text=msg_text,
                    parse_mode="HTML"
                )
            except Exception:
                pass
        elif update.message:
            try:
                await update.message.delete()
            except Exception:
                pass
            
            from handlers.start import _welcome_messages, register_welcome_messages
            msg_ids = _welcome_messages.get(user_id, [])
            edited = False
            if msg_ids:
                for mid in msg_ids:
                    try:
                        await context.bot.edit_message_text(
                            chat_id=update.effective_chat.id,
                            message_id=mid,
                            text=msg_text,
                            parse_mode="HTML"
                        )
                        edited = True
                        break
                    except Exception:
                        pass
            
            if not edited:
                try:
                    new_msg = await context.bot.send_message(
                        chat_id=update.effective_chat.id,
                        text=msg_text,
                        parse_mode="HTML"
                    )
                    register_welcome_messages(user_id, [new_msg.message_id])
                except Exception:
                    pass
        return True
    return False


def rate_limiter(func):
    async def wrapper(update: Update, context):
        if not update or not update.effective_user:
            return await func(update, context)

        # Callback approve/reject admin di grup: biarkan handler cek ADMIN_IDS sendiri
        # agar klik non-admin tidak menimpa/merusak kartu verifikasi di grup.
        is_vip_admin_cb = bool(
            update.callback_query
            and update.callback_query.data
            and (
                update.callback_query.data.startswith("vip_admin_approve_")
                or update.callback_query.data.startswith("vip_admin_reject_")
            )
        )
        if not is_vip_admin_cb and await check_maintenance_and_block(update, context):
            return

        user_id = update.effective_user.id
        _user_last_active[user_id] = time.time()

        # Cooldown Anti-Spam (smart debounce) untuk klik tombol inline DAN command text (dimulai dengan /)
        is_cmd = bool(update.message and update.message.text and update.message.text.startswith("/"))
        if update.callback_query or is_cmd:
            now = time.time()
            last_click = _user_last_click.get(user_id, 0)
            if now - last_click < USER_CLICK_COOLDOWN:
                if update.callback_query:
                    try:
                        await update.callback_query.answer()
                    except Exception:
                        pass
                return
            _user_last_click[user_id] = now

        # --- FORCE JOIN CHANNEL CHECK ---
        if is_vip_admin_cb or (update.callback_query and update.callback_query.data == "check_channel_join"):
            pass
        else:
            from middleware.auth import require_channel_join
            if not await require_channel_join(update, context):
                return

        async with global_semaphore:
            async with user_semaphores[user_id]:
                return await func(update, context)

    wrapper.__name__ = func.__name__
    return wrapper


def file_rate_limiter(func):
    async def wrapper(update: Update, context):
        if not update or not update.effective_user:
            return await func(update, context)

        # Callback approve/reject admin di grup: biarkan handler cek ADMIN_IDS sendiri
        # agar klik non-admin tidak menimpa/merusak kartu verifikasi di grup.
        is_vip_admin_cb = bool(
            update.callback_query
            and update.callback_query.data
            and (
                update.callback_query.data.startswith("vip_admin_approve_")
                or update.callback_query.data.startswith("vip_admin_reject_")
            )
        )
        if not is_vip_admin_cb and await check_maintenance_and_block(update, context):
            return

        user_id = update.effective_user.id
        _user_last_active[user_id] = time.time()

        # --- FORCE JOIN CHANNEL CHECK ---
        from middleware.auth import require_channel_join
        if not await require_channel_join(update, context):
            return

        # File processing pakai semaphore berat
        async with global_semaphore:
            return await func(update, context)

    wrapper.__name__ = func.__name__
    return wrapper


def light_rate_limiter(func):
    """Rate limiter untuk command navigasi ringan (menu, back, start) — tidak blokir proses file."""
    async def wrapper(update: Update, context):
        if not update or not update.effective_user:
            return await func(update, context)

        # Callback approve/reject admin di grup: biarkan handler cek ADMIN_IDS sendiri
        # agar klik non-admin tidak menimpa/merusak kartu verifikasi di grup.
        is_vip_admin_cb = bool(
            update.callback_query
            and update.callback_query.data
            and (
                update.callback_query.data.startswith("vip_admin_approve_")
                or update.callback_query.data.startswith("vip_admin_reject_")
            )
        )
        if not is_vip_admin_cb and await check_maintenance_and_block(update, context):
            return

        user_id = update.effective_user.id
        _user_last_active[user_id] = time.time()

        # Simpan kode referral /start ref_<id> sebelum dicegat force-sub channel
        if update.message and update.message.text and update.message.text.startswith("/start "):
            parts = update.message.text.strip().split(maxsplit=1)
            if len(parts) == 2 and parts[1].startswith("ref_"):
                try:
                    from handlers.start import remember_pending_referral
                    remember_pending_referral(user_id, int(parts[1].replace("ref_", "")))
                except ValueError:
                    pass

        # --- FORCE JOIN CHANNEL CHECK ---
        if is_vip_admin_cb or (update.callback_query and update.callback_query.data == "check_channel_join"):
            pass
        else:
            from middleware.auth import require_channel_join
            if not await require_channel_join(update, context):
                return

        is_cmd = bool(update.message and update.message.text and update.message.text.startswith("/"))
        if is_cmd:
            now = time.time()
            last_click = _user_last_click.get(user_id, 0)
            if now - last_click < USER_CLICK_COOLDOWN:
                return
            _user_last_click[user_id] = now

        # Jalankan langsung tanpa antrean semaphore atau jeda cooldown untuk interaksi tombol inline
        return await func(update, context)

    wrapper.__name__ = func.__name__
    return wrapper


# ── Error handler ─────────────────────────────────────────────────────────────
async def error_handler(update: object, context):
    from telegram.error import NetworkError, TimedOut, Conflict
    if isinstance(context.error, (NetworkError, TimedOut, Conflict)):
        logger.warning("Network error (auto-retry): %s", context.error)
        return

    logger.error("Exception:", exc_info=context.error)

    now = time.time()
    err_type = type(context.error).__name__
    if now - _error_last_sent.get(err_type, 0) < ERROR_ALERT_COOLDOWN:
        return
    _error_last_sent[err_type] = now

    import traceback
    from config import ADMIN_IDS
    tb = "".join(traceback.format_exception(type(context.error), context.error, context.error.__traceback__))
    short_tb = tb[-1500:] if len(tb) > 1500 else tb
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(
                chat_id=admin_id,
                text=f"<b>ERROR BOT</b>\n<code>{err_type}</code>\n<pre>{short_tb}</pre>",
                parse_mode="HTML",
            )
        except Exception:
            pass

    if isinstance(update, Update) and update.message:
        await update.message.reply_text("Terjadi kesalahan. Ketik /reset untuk mereset sesi.")


# ── Text & file routers ───────────────────────────────────────────────────────
async def text_router(update: Update, context):
    if not update.message:
        return
    user_id = update.effective_user.id
    sess = db.get_session(user_id)
    if not sess:
        return

    state = sess.get("state")
    text = (update.message.text or "").strip().lower()

    # "selesai" / "done" sebagai teks biasa (bukan /done command)
    if text in ("selesai", "done") and state not in (BROADCAST_STATE, MEDIA_BROADCAST_STATE):
        await done_router(update, context)
        return

    route = {
        **{v: handle_admin_navy for v in AN_STATES.values()},
        MERGE_NAMING:     handle_merge_naming,
        VCF2TXT_NAMING:   handle_vcftotxt_naming,
        VCF2TXT_DELIVERY: handle_v2t_delivery_text,
        PECAH_S1:         handle_pecahvcf_per_file,
        PECAH_S2:         handle_pecahvcf_delivery_text,
        PECAHTXT_S1:      handle_pecahtxt_per_file,
        PECAHTXT_S2:      handle_pecahtxt_delivery_text,
        RENAME_S1:        handle_rename_contact_name,
        RENAME_S2:        handle_rename_file_name,
        RENAME_S3:        handle_rename_start_num,
        S1:               handle_ttv_contact_name,
        S2:               handle_ttv_per_file,
        S3:               handle_ttv_file_name,
        S4:               handle_ttv_awalan,
        S6:               handle_ttv_delivery_text,
        XTV_S1:           handle_xtv_contact_name,
        XTV_S2:           handle_xtv_per_file,
        XTV_S3:           handle_xtv_file_name,
        XTV_S4:           handle_xtv_awalan,
        XTV_S6:           handle_xtv_delivery_text,
        S_WAIT_TEXT:      handle_manual_text,
        S_WAIT_CONTACTNAME: handle_manual_contact_name,
        S_WAIT_FILENAME:  handle_manual_file_name,
        WALINKWEB_S1:     handle_walinkweb_msg,
        WALINK_S1:        handle_walink_msg,
        BROADCAST_STATE:  handle_broadcast_msg,
        NEWMEMBER_STATE:  handle_newmember_id,
        DELMEMBER_STATE:  handle_delmember_id,
        MEDIA_BROADCAST_STATE: handle_broadcast_media,
        ADDNUM_S1:        handle_addnum_numbers_text,
        ADDNUM_S2:        handle_addnum_label_text,
        REDEEM_STATE:     handle_redeem_text,
    }
    handler = route.get(state)
    if handler:
        await handler(update, context)


async def file_router(update: Update, context):
    if not update.message:
        return
    user_id = update.effective_user.id
    sess = db.get_session(user_id)
    if not sess:
        return

    state = sess.get("state")
    is_doc = bool(update.message.document)

    doc_states = {
        MERGE_STATE:    (handle_merge_file,       "file VCF atau TXT berupa DOKUMEN"),
        VCF2TXT_STATE:  (handle_vcftotxt_file,    "file VCF berupa DOKUMEN"),
        PECAH_S0:       (handle_pecahvcf_file,    "file VCF berupa DOKUMEN"),
        PECAHTXT_S0:    (handle_pecahtxt_file,    "file TXT berupa DOKUMEN"),
        RENAME_S0:      (handle_rename_file,      "file VCF berupa DOKUMEN"),
        S0:             (handle_ttv_file,         "file TXT berupa DOKUMEN"),
        S5:             (handle_ttv_file,         "file TXT berupa DOKUMEN"),
        VS_WAIT_FILE:   (handle_vs_file,          "file TXT berupa DOKUMEN"),
        VS_COLLECTING:  (handle_vs_file,          "file TXT berupa DOKUMEN"),
        XTV_S0:         (handle_xtv_file,         "file XLSX/CSV berupa DOKUMEN"),
        COUNT_STATE:    (handle_count_file,       "file VCF atau TXT berupa DOKUMEN"),
        XLSX2TXT_STATE: (handle_xlsxtotxt_file,   "file XLSX/CSV berupa DOKUMEN"),
        DUPLICAT_STATE: (handle_duplikat_file,    "file VCF atau TXT berupa DOKUMEN"),
        WALINK_S0:      (handle_walink_file,      "file XLSX, CSV, TXT, atau VCF berupa DOKUMEN"),
        WALINKWEB_S0:   (handle_walinkweb_file,   "file XLSX, CSV, TXT, atau VCF berupa DOKUMEN"),
        CLEANUP_STATE:  (handle_cleanup_file,     "file VCF atau TXT berupa DOKUMEN"),
        ADDNUM_S0:      (handle_addnum_file,      "file VCF berupa DOKUMEN"),
    }

    if state in doc_states:
        handler, hint = doc_states[state]
        if not is_doc:
            await update.message.reply_text(f"Kirim {hint}.")
            return

        # Centralized Disk protection checks (non-blocking via thread pool)
        import asyncio as _asyncio
        from middleware.session import check_global_disk_limit, check_session_disk_limit
        if not await _asyncio.to_thread(check_global_disk_limit):
            await update.message.reply_text("⚠️ <b>[ DISK VPS PENUH ]</b>\nDisk penyimpanan penuh. Mohon hubungi admin.", parse_mode="HTML")
            return
        if not await _asyncio.to_thread(check_session_disk_limit, user_id):
            await update.message.reply_text("⚠️ <b>[ LIMIT DISK SESI ]</b>\nSesi Anda melebihi batas penggunaan folder (maks 200 MB). Ketik /reset untuk membersihkan sesi.", parse_mode="HTML")
            return

        await handler(update, context)
    elif state == MEDIA_BROADCAST_STATE:
        await handle_broadcast_media(update, context)


async def done_router(update: Update, context):
    user_id = update.effective_user.id
    sess = db.get_session(user_id)
    
    if update.callback_query:
        await update.callback_query.answer()
        
        class WrappedUpdate:
            def __init__(self, original_update, msg):
                self._update = original_update
                self.message = msg
            def __getattr__(self, name):
                return getattr(self._update, name)
                
        update = WrappedUpdate(update, update.callback_query.message)

    if not sess or not sess.get("state"):
        await update.message.reply_text("Tidak ada proses aktif.")
        return

    state = sess.get("state")
    route = {
        MERGE_STATE:    handle_merge_done,
        VCF2TXT_STATE:  handle_vcftotxt_done,
        PECAH_S0:       handle_pecahvcf_done,
        PECAHTXT_S0:    handle_pecahtxt_done,
        S0:             handle_ttv_done,
        S5:             handle_ttv_done,
        VS_WAIT_FILE:   handle_vs_done,
        VS_COLLECTING:  handle_vs_done,
        XTV_S0:         handle_xtv_done,
        COUNT_STATE:    handle_count_done,
        XLSX2TXT_STATE: handle_xlsxtotxt_done,
        RENAME_S0:      handle_rename_done,
        CLEANUP_STATE:  handle_cleanup_done,
        DUPLICAT_STATE: handle_duplikat_done,
        ADDNUM_S1:      handle_addnum_done,
    }
    handler = route.get(state)
    if handler:
        await handler(update, context)
    else:
        await update.message.reply_text("Tidak ada proses aktif yang bisa diselesaikan.")


# ── check_channel_join callback ────────────────────────────────────────────────
async def cb_check_channel_join(update: Update, context):
    query = update.callback_query
    user_id = query.from_user.id

    from middleware.auth import _membership_cache, check_channel_membership
    # Hapus cache agar status terbaru dicek
    _membership_cache.pop(user_id, None)

    is_member = await check_channel_membership(context.bot, user_id)
    if is_member:
        # Langsung jawab tanpa popup lalu redirect ke menu utama + berikan VIP trial jika user baru
        await query.answer()
        from handlers.start import handle_back_to_start, process_new_user_onboarding
        menu_msg_id = await handle_back_to_start(update, context)
        user = query.from_user
        asyncio.create_task(
            process_new_user_onboarding(
                context.bot,
                user,
                user.first_name or "Kawan",
                menu_msg_id,
                chat_id=query.message.chat_id if query.message else user.id,
            )
        )
    else:
        # Edit pesan di tempat, bukan popup show_alert
        await query.answer()
        from config import FORCE_SUB_CHANNEL, FORCE_SUB_LINK
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        channel_display = FORCE_SUB_CHANNEL if str(FORCE_SUB_CHANNEL).startswith("@") else "@tutorialnotceve"
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("MASUK CHANNEL", url=FORCE_SUB_LINK, style="primary")],
            [InlineKeyboardButton("SUDAH BERGABUNG", callback_data="check_channel_join", style="success")]
        ])
        try:
            await query.edit_message_text(
                text=(
                    "               <b>\u00ab VERIFIKASI MEMBER \u00bb</b>\n\n"
                    f"Kamu belum tergabung di channel {channel_display}.\n\n"
                    "Pastikan kamu sudah join, lalu klik <b>SUDAH BERGABUNG</b> kembali."
                ),
                parse_mode="HTML",
                reply_markup=keyboard
            )
        except Exception:
            pass



# ── show_vip_menu callback ─────────────────────────────────────────────────────
async def cb_show_vip_menu(update: Update, context):
    """
    Callback dari tombol 'Lihat Paket VIP' di require_member.
    Jawab query lalu edit/tampilkan pesan VIP langsung.
    """
    query = update.callback_query
    await query.answer()

    if VIP_PAKASIR_MODE:
        from handlers.vip_pakasir import cmd_vip
        await cmd_vip(update, context)
    else:
        from handlers.vip import cmd_vip
        await cmd_vip(update, context)


# ── show_referral_menu callback ────────────────────────────────────────────────
async def cb_show_referral_menu(update: Update, context):
    """
    Callback dari tombol 'Dapatkan VIP Gratis' di require_member.
    Jawab query lalu tampilkan halaman referral langsung secara in-place.
    """
    query = update.callback_query
    await query.answer()

    from handlers.referral import cmd_referral
    await cmd_referral(update, context)


# ── Scheduled jobs ────────────────────────────────────────────────────────────
async def _job_expire_vip(context):
    lock = get_job_lock("expire")
    if lock.locked():
        return
    async with lock:
        count = await adb.expire_vip_members()
        if count:
            logger.info("[JOB] %d VIP expired", count)


async def _job_cleanup_sessions(context):
    lock = get_job_lock("cleanup")
    if lock.locked():
        return
    async with lock:
        MEM_CLEANUP_TIMEOUT = SESSION_STUCK_TIMEOUT  # Dari config.py (default 4 jam)
        from middleware.session import clear_user_dir
        tmp_base = os.path.join("tmp", "sessions")
        if not os.path.exists(tmp_base):
            return

        now = time.time()
        cleaned = 0
        for uid_str in os.listdir(tmp_base):
            if not uid_str.isdigit():
                continue
            path = os.path.join(tmp_base, uid_str)
            try:
                if os.path.isdir(path) and (now - os.path.getmtime(path)) > SESSION_STUCK_TIMEOUT:
                    sess = db.get_session(int(uid_str))
                    if not sess or not sess.get("state"):
                        clear_user_dir(int(uid_str))
                        cleaned += 1
            except Exception:
                pass
        if cleaned:
            logger.info("[JOB] Cleaned %d stuck session dirs", cleaned)

        # Cleanup semaphores untuk user lama tidak aktif
        inactive = []
        now = time.time()
        for uid in list(user_semaphores.keys()):
            last_active = _user_last_active.get(uid, 0)
            if last_active == 0:
                user = await adb.get_user(uid)
                if user:
                    try:
                        from datetime import datetime
                        last_active_dt = datetime.fromisoformat(dict(user)["last_active"])
                        last_active = last_active_dt.timestamp()
                    except Exception:
                        pass

            if now - last_active > MEM_CLEANUP_TIMEOUT:
                sem = user_semaphores.get(uid)
                if sem is None or sem._value == MAX_CONCURRENT_PER_USER:
                    inactive.append(uid)

        for uid in inactive:
            user_semaphores.pop(uid, None)
            _user_last_click.pop(uid, None)
            _user_last_active.pop(uid, None)
        if inactive:
            logger.info("[JOB] Cleaned %d inactive semaphores, click timers, and active trackers", len(inactive))

        cleaned_cache = await adb.cleanup_stale_sessions()
        if cleaned_cache:
            logger.info("[JOB] Cleaned %d stale session cache", cleaned_cache)

        # Cleanup welcome messages dan locks/timers di seluruh handler untuk mencegah memory leak
        try:
            from handlers.start import _welcome_messages
            import handlers.txttovcf
            import handlers.vcfsimple
            import handlers.pecahtxt
            import handlers.pecahvcf
            import handlers.vcftotxt
            import handlers.xlsxtovcf
            import handlers.merge
            import handlers.admin_navy
            import handlers.count
            import handlers.duplikat
            import handlers.rename
            import handlers.walink
            import handlers.walinkweb
            import handlers.xlsxtotxt
            import handlers.cleanup
            import handlers.manual
            import handlers.addnum

            active_uids = set(_welcome_messages.keys())
            active_uids.update(handlers.txttovcf._user_locks.keys())
            active_uids.update(handlers.vcfsimple._user_locks.keys())
            active_uids.update(handlers.pecahtxt._user_locks.keys())
            active_uids.update(handlers.pecahvcf._user_locks.keys())
            active_uids.update(handlers.vcftotxt._user_locks.keys())
            active_uids.update(handlers.xlsxtovcf._user_locks.keys())
            active_uids.update(handlers.merge._user_locks.keys())
            active_uids.update(handlers.admin_navy._user_locks.keys())
            active_uids.update(handlers.count._user_locks.keys())
            active_uids.update(handlers.duplikat._user_locks.keys())
            active_uids.update(handlers.rename._user_locks.keys())
            active_uids.update(handlers.walink._processing)
            active_uids.update(handlers.walinkweb._processing)
            active_uids.update(handlers.walinkweb._user_locks.keys())
            active_uids.update(handlers.xlsxtotxt._master_locks.keys())
            active_uids.update(handlers.cleanup._user_locks.keys())
            active_uids.update(handlers.manual._user_locks.keys())
            active_uids.update(handlers.addnum._user_locks.keys())
            active_uids.update(handlers.txttovcf._user_timers.keys())
            active_uids.update(handlers.vcfsimple._user_timers.keys())
            active_uids.update(handlers.pecahtxt._user_timers.keys())
            active_uids.update(handlers.pecahvcf._user_timers.keys())

            inactive_ids = []
            from datetime import datetime
            now = datetime.now()
            for uid in active_uids:
                user = await adb.get_user(uid)
                if user:
                    try:
                        last = datetime.fromisoformat(dict(user)["last_active"])
                        if (now - last).total_seconds() > MEM_CLEANUP_TIMEOUT:
                            inactive_ids.append(uid)
                    except Exception:
                        inactive_ids.append(uid)
                else:
                    inactive_ids.append(uid)

            if inactive_ids:
                for uid in inactive_ids:
                    _welcome_messages.pop(uid, None)
                    # Cleanup per-user transition lock juga agar tidak memory leak
                    try:
                        from handlers.start import _transition_locks
                        _transition_locks.pop(uid, None)
                    except Exception:
                        pass
                
                handlers.txttovcf.cleanup_inactive_users(inactive_ids)
                handlers.vcfsimple.cleanup_inactive_users(inactive_ids)
                handlers.pecahtxt.cleanup_inactive_users(inactive_ids)
                handlers.pecahvcf.cleanup_inactive_users(inactive_ids)
                handlers.vcftotxt.cleanup_inactive_users(inactive_ids)
                handlers.xlsxtovcf.cleanup_inactive_users(inactive_ids)
                handlers.merge.cleanup_inactive_users(inactive_ids)
                handlers.admin_navy.cleanup_inactive_users(inactive_ids)
                handlers.count.cleanup_inactive_users(inactive_ids)
                handlers.duplikat.cleanup_inactive_users(inactive_ids)
                handlers.rename.cleanup_inactive_users(inactive_ids)
                handlers.walink.cleanup_inactive_users(inactive_ids)
                handlers.walinkweb.cleanup_inactive_users(inactive_ids)
                handlers.xlsxtotxt.cleanup_inactive_users(inactive_ids)
                handlers.cleanup.cleanup_inactive_users(inactive_ids)
                handlers.manual.cleanup_inactive_users(inactive_ids)
                handlers.addnum.cleanup_inactive_users(inactive_ids)
                
                logger.info("[JOB] Cleaned %d inactive users from welcome messages and handler locks/timers", len(inactive_ids))
        except Exception as e_cleanup:
            logger.error("[JOB] Error during active users memory cleanup: %s", e_cleanup)

        # Force garbage collection setelah cleanup besar untuk bebaskan RAM segera
        import gc
        gc.collect()
        logger.debug("[JOB] GC collect selesai")




async def _job_notify_expiry(context):
    lock = get_job_lock("notify")
    if lock.locked():
        return
    async with lock:
        try:
            from telegram.error import Forbidden, TelegramError
            for u in await adb.get_users_for_expiry_notif():
                uid = u["id"]
                try:
                    await context.bot.send_message(
                        chat_id=uid,
                        text="Masa aktif VIP kamu tinggal 24 jam lagi. Perpanjang agar fitur tetap aktif.",
                    )
                    await adb.mark_expiry_notified(uid)
                except Forbidden:
                    # User block bot — langsung mark notified agar tidak diproses ulang
                    await adb.mark_expiry_notified(uid)
                    logger.debug("[JOB] notify_expiry: user %d block bot, marked notified", uid)
                except TelegramError as e:
                    logger.debug("[JOB] notify_expiry: gagal kirim ke %d: %s", uid, e)
                except Exception as e:
                    logger.debug("[JOB] notify_expiry: error user %d: %s", uid, e)
        except Exception:
            pass



async def job_expire_pending_payments(context):
    """Expire QRIS payment yang sudah melewati batas waktu (default 10 menit), hapus pesan QR, dan beritahu user."""
    try:
        expire_minutes = MANUAL_QRIS_EXPIRE_MINUTES
        expired_payments = await adb.get_and_expire_old_pending_payments(minutes=expire_minutes)
        
        if expired_payments:
            logger.info("[Job] expire_pending_payments: memproses %d transaksi kedaluwarsa", len(expired_payments))
            for p in expired_payments:
                # 1. Hapus pesan QR di Telegram
                qr_chat_id = p.get("qr_chat_id")
                qr_message_id = p.get("qr_message_id")
                if qr_chat_id and qr_message_id:
                    try:
                        await context.bot.delete_message(chat_id=qr_chat_id, message_id=qr_message_id)
                        logger.info("[Job] Berhasil menghapus pesan QR untuk order %s", p["order_id"])
                    except Exception as e:
                        logger.debug("[Job] Gagal menghapus pesan QR untuk order %s: %s", p["order_id"], e)
                
                # 2. Kirim / edit notifikasi kedaluwarsa secara rapi (terdaftar di welcome_messages agar tidak numpuk)
                try:
                    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
                    from handlers.start import transition_to_handler
                    text_msg = (
                        f"<b>[ PEMBAYARAN KEDALUWARSA ]</b>\n"
                        f"<blockquote>• Order ID : <code>{p['order_id']}</code>\n"
                        f"• Batas    : <code>{expire_minutes} Menit</code></blockquote>\n"
                        f"Batas waktu pembayaran QRIS telah habis. Silakan pilih paket kembali jika masih ingin membeli VIP."
                    )
                    kb_exp = InlineKeyboardMarkup([
                        [InlineKeyboardButton("BELI VIP LAGI", callback_data="show_vip_menu", style="primary")],
                        [InlineKeyboardButton("MENU UTAMA", callback_data="back_to_start", style="danger")],
                    ])
                    await transition_to_handler(
                        context.bot,
                        p["user_id"],
                        p["user_id"],
                        text_msg,
                        reply_markup=kb_exp,
                    )
                except Exception as e:
                    logger.debug("[Job] Gagal mengirim notifikasi kedaluwarsa ke user %s: %s", p["user_id"], e)
    except Exception as exc:
        logger.error("[Job] expire_pending_payments error: %s", exc)


async def job_cleanup_disk(context):
    """Hapus session files user yang sudah tidak aktif > 24 jam."""
    try:
        from middleware.session import cleanup_old_sessions
        count = cleanup_old_sessions(max_age_hours=24)
        if count > 0:
            logger.info("[Job] cleanup_disk: removed %d stale session dirs", count)
    except Exception as exc:
        logger.error("[Job] cleanup_disk error: %s", exc)


# ── Health check ──────────────────────────────────────────────────────────────
def _run_health_server():
    from aiohttp import web

    async def health(request):
        try:
            from database import db as _db
            stats = _db.get_in_memory_stats()
            return web.json_response({
                "status": "ok",
                "uptime": int(time.time() - _start_time),
                **stats,
            })
        except Exception as e:
            return web.json_response({"status": "error", "error": str(e)}, status=500)

    app = web.Application()
    app.router.add_get("/health", health)
    # FIX: gunakan HEALTH_PORT dari config (bukan os.getenv ulang)
    web.run_app(app, host="127.0.0.1", port=HEALTH_PORT, print=None, handle_signals=False)


# ── main ────────────────────────────────────────────────────────────────────────
def main():
    # Explicitly initialize SQLite database and connection pool
    from database.db import init_db
    init_db()

    # Health check server (background)
    threading.Thread(target=_run_health_server, daemon=True, name="health-server").start()
    # FIX: gunakan HEALTH_PORT dari config (konsisten)
    logger.info("Health check server started on port %s", HEALTH_PORT)

    async def startup_init(application):
        try:
            import asyncio
            from concurrent.futures import ThreadPoolExecutor
            import atexit
            loop = asyncio.get_running_loop()
            executor = ThreadPoolExecutor(max_workers=16, thread_name_prefix="asyncio-worker")
            loop.set_default_executor(executor)
            atexit.register(executor.shutdown, wait=False)
            logger.info("✅ Event loop default executor configured with 16 threads")
        except Exception as e:
            logger.error("Failed to set default executor: %s", e)

        try:
            from database.db_async import adb
            expired = await adb.expire_vip_members()
            if expired:
                logger.info("Startup: %d VIP expired", expired)
        except Exception as e:
            logger.error("Startup VIP expiration failed: %s", e)

    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .base_url(f"http://127.0.0.1:{LOCAL_BOT_API_PORT}/bot")
        .base_file_url(f"http://127.0.0.1:{LOCAL_BOT_API_PORT}/file/bot")
        .local_mode(True)
        .defaults(Defaults(parse_mode=ParseMode.HTML))
        .concurrent_updates(128)      # 128 update paralel
        .connection_pool_size(128)    # 128 koneksi ke Local Bot API
        .pool_timeout(60)
        .read_timeout(30)
        .write_timeout(120)
        .connect_timeout(30)
        .post_init(startup_init)
        .build()
    )


    # ── Command handlers ──
    app.add_handler(CommandHandler("start",                              light_rate_limiter(cmd_start)))
    app.add_handler(CommandHandler(["reset", "resetdatabase"],          rate_limiter(cmd_reset)))
    from handlers.admin_panel import cmd_admin_panel, handle_admin_panel_callback
    app.add_handler(CommandHandler(["admin", "Admin"],                  light_rate_limiter(cmd_admin_panel)))
    app.add_handler(CommandHandler(["adminnavy", "navy"],               light_rate_limiter(cmd_admin)))
    app.add_handler(CommandHandler("txttovcf",                          light_rate_limiter(cmd_txttovcf)))
    app.add_handler(CommandHandler("vcfsimple",                         light_rate_limiter(cmd_vcfsimple)))
    app.add_handler(CommandHandler("xlsxtovcf",                         light_rate_limiter(cmd_xlsxtovcf)))
    app.add_handler(CommandHandler("xlsxtotxt",                         light_rate_limiter(cmd_xlsxtotxt)))
    app.add_handler(CommandHandler("merge",                             light_rate_limiter(cmd_merge)))
    app.add_handler(CommandHandler("vcftotxt",                          light_rate_limiter(cmd_vcftotxt)))
    app.add_handler(CommandHandler("pecahvcf",                          light_rate_limiter(cmd_pecahvcf)))
    app.add_handler(CommandHandler("pecahtxt",                          light_rate_limiter(cmd_pecahtxt)))
    app.add_handler(CommandHandler("rename",                            light_rate_limiter(cmd_rename)))
    app.add_handler(CommandHandler("count",                             light_rate_limiter(cmd_count)))
    app.add_handler(CommandHandler("duplikat",                          light_rate_limiter(cmd_duplikat)))
    app.add_handler(CommandHandler("walink",                            light_rate_limiter(cmd_walink)))
    app.add_handler(CommandHandler("walinkweb",                         light_rate_limiter(cmd_walinkweb)))
    app.add_handler(CommandHandler("cleanup",                           light_rate_limiter(cmd_cleanup)))
    app.add_handler(CommandHandler("manual",                            light_rate_limiter(cmd_manual)))
    app.add_handler(CommandHandler(["broadcast", "brodcast", "Brodcast"], rate_limiter(cmd_broadcast)))
    app.add_handler(CommandHandler("mediabroadcast",                    rate_limiter(cmd_media_broadcast)))
    app.add_handler(CommandHandler("stopbroadcast",                     rate_limiter(cmd_stop_broadcast)))
    app.add_handler(CommandHandler("newmember",                         rate_limiter(cmd_newmember)))
    app.add_handler(CommandHandler(["delmember", "copotmember"],        rate_limiter(cmd_delmember)))
    app.add_handler(CommandHandler(["referal", "referral"],             light_rate_limiter(cmd_referral)))
    app.add_handler(CommandHandler("daftar",                            rate_limiter(cmd_daftar)))
    app.add_handler(CommandHandler("vip",                               light_rate_limiter(cmd_vip)))
    app.add_handler(CommandHandler("addvip",                            rate_limiter(cmd_addvip)))
    app.add_handler(CommandHandler("delvip",                            rate_limiter(cmd_delvip)))
    app.add_handler(CommandHandler("stat",                              rate_limiter(cmd_stat)))
    app.add_handler(CommandHandler("backup",                            rate_limiter(cmd_backup)))
    app.add_handler(CommandHandler("akun",                              light_rate_limiter(cmd_akun)))
    app.add_handler(CommandHandler("addnum",                            light_rate_limiter(cmd_addnum)))
    app.add_handler(CommandHandler("done",                              rate_limiter(done_router)))
    app.add_handler(CommandHandler("redeem",                            light_rate_limiter(handle_redeem_text)))
    app.add_handler(CommandHandler("addpromo",                          rate_limiter(cmd_addpromo)))
    app.add_handler(CommandHandler("delpromo",                          rate_limiter(cmd_delpromo)))
    app.add_handler(CommandHandler("listpromo",                         rate_limiter(cmd_listpromo)))

    # ── Callback handlers ──
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_redeem_callback), pattern="^vip_redeem_code$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(cb_check_channel_join),  pattern="^check_channel_join$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(cb_show_vip_menu),       pattern="^show_vip_menu$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(cb_show_referral_menu),  pattern="^show_referral_menu$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_back_to_start),   pattern="^back_to_start$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_ttv_style_callback), pattern="^ttv_style_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_ttv_numstyle_callback), pattern="^ttv_numstyle_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_ttv_delivery_callback), pattern="^ttv_deliv_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_xtv_style_callback), pattern="^xtv_style_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_xtv_numstyle_callback), pattern="^xtv_numstyle_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_xtv_delivery_callback), pattern="^xtv_deliv_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_v2t_delivery_callback), pattern="^v2t_deliv_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_pecahtxt_delivery_callback), pattern="^pecahtxt_deliv_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_pecahvcf_delivery_callback), pattern="^pecahvcf_deliv_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_duplikat_help_callback), pattern="^show_duplikat_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_rename_numstyle_callback), pattern="^rename_numstyle_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_rename_delivery_callback), pattern="^rename_deliv_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_count_help_callback), pattern="^show_count_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_txttovcf_help_callback), pattern="^show_txttovcf_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_vcfsimple_help_callback), pattern="^show_vcfsimple_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_xlsxtovcf_help_callback), pattern="^show_xlsxtovcf_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_vcftotxt_help_callback), pattern="^show_vcftotxt_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_xlsxtotxt_help_callback), pattern="^show_xlsxtotxt_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_merge_help_callback), pattern="^show_merge_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_pecahvcf_help_callback), pattern="^show_pecahvcf_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_pecahtxt_help_callback), pattern="^show_pecahtxt_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_rename_help_callback), pattern="^show_rename_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_walink_help_callback), pattern="^show_walink_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_walinkweb_help_callback), pattern="^show_walinkweb_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_cleanup_help_callback), pattern="^show_cleanup_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_manual_help_callback), pattern="^show_manual_help$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_manual_format_callback), pattern="^manual_fmt_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_admin_help_callback), pattern="^show_admin_help$"))
    app.add_handler(CallbackQueryHandler(rate_limiter(handle_reset_callback),  pattern="^admin_db_reset"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_admin_panel_callback), pattern="^admin_"))
    app.add_handler(CallbackQueryHandler(rate_limiter(handle_redeem_points),   pattern="^redeem_ref_"))
    app.add_handler(CallbackQueryHandler(rate_limiter(done_router),            pattern="^done$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_addnum_numbers_done_callback), pattern="^addnum_numbers_done$"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_addnum_label_callback), pattern="^addnum_lbl_"))
    app.add_handler(CallbackQueryHandler(light_rate_limiter(handle_show_addnum_help_callback), pattern="^show_addnum_help$"))
    app.add_handler(CallbackQueryHandler(rate_limiter(handle_addnum_done), pattern="^addnum_done$"))

    if VIP_PAKASIR_MODE:
        app.add_handler(CommandHandler("pendingvip",                                    rate_limiter(cmd_pending_vip)))
        app.add_handler(CommandHandler("chatid",                                        cmd_chatid))
        app.add_handler(CallbackQueryHandler(rate_limiter(handle_buy_vip),              pattern="^buy_vip_"))
        app.add_handler(CallbackQueryHandler(rate_limiter(handle_check_payment),        pattern="^check_payment_"))
        app.add_handler(CallbackQueryHandler(rate_limiter(handle_cancel_payment),       pattern="^cancel_payment_"))
        app.add_handler(CallbackQueryHandler(rate_limiter(handle_vip_history),          pattern="^vip_history$"))
        app.add_handler(CallbackQueryHandler(rate_limiter(handle_confirm_paid),         pattern="^confirm_paid_"))
        app.add_handler(CallbackQueryHandler(rate_limiter(handle_admin_approve_payment), pattern="^vip_admin_approve_"))
        app.add_handler(CallbackQueryHandler(rate_limiter(handle_admin_reject_payment),  pattern="^vip_admin_reject_"))

    # ── Message handlers ──
    app.add_handler(MessageHandler(
        filters.Document.ALL | filters.PHOTO | filters.VIDEO | filters.ANIMATION,
        file_rate_limiter(file_router),
    ))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, light_rate_limiter(text_router)))

    # ── Error handler ──
    app.add_error_handler(error_handler)





    # ── Scheduled jobs ──
    app.job_queue.run_repeating(_job_expire_vip,               interval=JOB_EXPIRE_VIP_INTERVAL,       first=60)
    app.job_queue.run_repeating(_job_cleanup_sessions,         interval=JOB_CLEANUP_SESSION_INTERVAL,  first=120)
    app.job_queue.run_repeating(_job_notify_expiry,            interval=JOB_NOTIFY_EXPIRY_INTERVAL,    first=300)
    app.job_queue.run_repeating(job_expire_pending_payments,   interval=60,                            first=60)
    app.job_queue.run_repeating(job_cleanup_disk,              interval=JOB_CLEANUP_DISK_INTERVAL,     first=120)

    logger.info("Bot berjalan...")
    app.run_polling(drop_pending_updates=False, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()