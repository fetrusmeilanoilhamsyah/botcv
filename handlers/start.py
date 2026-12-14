import asyncio
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import ContextTypes
from database.db_async import adb
from database import db
from config import ADMIN_CONTACT, TUTORIAL_LINK, NEW_USER_TRIAL_DAYS
from middleware.auth import is_admin


_welcome_messages: dict = {}
_transition_locks: dict = {}  # per-user asyncio.Lock untuk mencegah race condition
_pending_referrals: dict = {}  # simpan ref_id sementara jika user baru tertahan force-sub channel


def remember_pending_referral(user_id: int, ref_id: int):
    """Simpan ref_id sementara di RAM (dibatasi 1000 entri agar bebas memory leak)."""
    if ref_id == user_id:
        return
    if len(_pending_referrals) >= 1000:
        _pending_referrals.pop(next(iter(_pending_referrals)), None)
    _pending_referrals[user_id] = ref_id


def _get_transition_lock(user_id: int) -> asyncio.Lock:
    if user_id not in _transition_locks:
        _transition_locks[user_id] = asyncio.Lock()
    return _transition_locks[user_id]


def register_welcome_messages(user_id: int, message_ids: list[int]):
    _welcome_messages[user_id] = message_ids


def clear_welcome_messages(user_id: int):
    """Hapus tracking welcome message setelah proses selesai.
    Wajib dipanggil di akhir setiap handler agar command berikutnya
    tidak mengedit pesan lama yang sudah jauh ke atas."""
    _welcome_messages.pop(user_id, None)


async def delete_welcome_messages(bot, user_id: int, chat_id: int):
    msg_ids = _welcome_messages.pop(user_id, [])
    if msg_ids:
        async def safe_delete(msg_id):
            try:
                await bot.delete_message(chat_id=chat_id, message_id=msg_id)
            except Exception:
                pass
        await asyncio.gather(*(safe_delete(msg_id) for msg_id in msg_ids))


async def transition_to_handler(bot, user_id: int, chat_id: int, text: str, reply_markup=None, update: Update = None):
    # Gunakan per-user lock agar tidak ada 2 transisi berjalan bersamaan untuk user yang sama.
    lock = _get_transition_lock(user_id)

    async with lock:
        # 1. Hapus command user di background agar tidak menambah latensi sebelum edit pesan
        if update and update.message:
            async def _del_cmd():
                try:
                    await update.message.delete()
                except Exception:
                    pass
            asyncio.create_task(_del_cmd())

        # Ambil pesan welcome yang sedang aktif
        msg_ids = _welcome_messages.get(user_id, [])
        if msg_ids:
            edit_msg_id = msg_ids[0]

            # Pesan-pesan lain di bawahnya kita hapus semuanya di background agar tidak memblokir edit pesan utama
            delete_ids = msg_ids[1:]
            if delete_ids:
                _welcome_messages[user_id] = [edit_msg_id]
                async def safe_delete(msg_id):
                    try:
                        await bot.delete_message(chat_id=chat_id, message_id=msg_id)
                    except Exception:
                        pass
                
                async def _delete_old_msgs_bg():
                    await asyncio.gather(*(safe_delete(msg_id) for msg_id in delete_ids))
                asyncio.create_task(_delete_old_msgs_bg())

            try:
                actual_markup = reply_markup if not isinstance(reply_markup, ReplyKeyboardRemove) else None

                msg = await bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=edit_msg_id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=actual_markup,
                    disable_web_page_preview=True
                )
                return msg
            except Exception as e:
                if "Message is not modified" in str(e):
                    class MockMessage:
                        def __init__(self, msg_id):
                            self.message_id = msg_id
                    return MockMessage(edit_msg_id)
                logging.getLogger(__name__).warning("Gagal mengedit pesan welcome: %s", e)

        # Fallback: Kirim pesan baru jika edit gagal / tidak ada welcome messages
        _welcome_messages.pop(user_id, None)
        msg = await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True
        )
        register_welcome_messages(user_id, [msg.message_id])
        return msg


def get_start_keyboard():
    """Stub: keyboard dihapus, semua handler tetap bisa import tanpa crash."""
    return None


def build_menu_text(first_name: str, user_id: int) -> str:
    fitur = (
        "<b>[ FITUR UTAMA ]</b>\n"
        "• /txttovcf — TXT KE VCF\n"
        "• /vcfsimple — VCF SIMPLE\n"
        "• /vcftotxt — VCF KE TXT\n"
        "• /adminnavy — ADMIN NAVY VCF\n"
        "• /merge — GABUNG FILE\n"
        "• /count — HITUNG KONTAK\n"
        "• /xlsxtovcf — EXCEL KE VCF\n"
        "• /xlsxtotxt — EXCEL KE TXT\n"
        "• /pecahvcf — PECAH VCF\n"
        "• /pecahtxt — PECAH TXT\n"
        "• /rename — RENAME VCF\n"
        "• /addnum — TAMBAH KONTAK VCF\n"
        "• /duplikat — BERSIHKAN DUPLIKAT\n"
        "• /cleanup — CLEANUP NOMOR\n"
        "• /manual — KONTAK MANUAL\n"
        "• /walink — LINK WA EXCEL\n"
        "• /walinkweb — LINK WA HTML\n\n"
        "<b>[ LAINNYA ]</b>\n"
        "• /vip — PAKET VIP\n"
        "• /referal — VIP GRATIS\n"
        "• /akun — INFO AKUN\n"
        "• /reset — RESET SESI"
    )
    if is_admin(user_id):
        fitur += (
            "\n<b>[ ADMIN ]</b>\n"
            "• /admin — PANEL KONTROL ADMIN"
        )

    return (
        f"<b>[ Halo, {first_name}! ]</b>\n"
        f"Selamat datang di <b>Haifee CV</b>. Pilih fitur di bawah:\n\n"
        f"{fitur}"
    )


async def send_fresh_start_menu(bot, user_id: int, chat_id: int, first_name: str):
    asyncio.create_task(delete_welcome_messages(bot, user_id, chat_id))
    menu_text = build_menu_text(first_name, user_id)

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("TUTORIAL", url=TUTORIAL_LINK, style="danger"),
            InlineKeyboardButton("DEVELOPER", url=f"https://t.me/{ADMIN_CONTACT.lstrip('@')}", style="primary")
        ]
    ])

    msg1 = await bot.send_message(
        chat_id=chat_id,
        text=menu_text,
        parse_mode="HTML",
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )

    register_welcome_messages(user_id, [msg1.message_id])
    return msg1


_new_user_menu_msg_id: dict = {}  # snapshot msg_id untuk notif VIP user baru


async def process_new_user_onboarding(
    bot,
    user,
    first_name: str,
    menu_msg_id: int | None,
    ref_arg: str | None = None,
    chat_id: int | None = None,
):
    """
    Onboarding atomik khusus user yang ID-nya BELUM PERNAH terdaftar di DB:
    - Berikan VIP gratis NEW_USER_TRIAL_DAYS hari (default 3 hari) tepat 1x seumur hidup.
    - Edit pesan menu utama in-place untuk menampilkan banner hadiah (zero stacking).
    - Proses referral jika datang dari /start ref_<id> (termasuk setelah lolos force-sub).
    Dipanggil baik dari cmd_start maupun setelah user baru klik 'SUDAH BERGABUNG' channel.
    """
    log = logging.getLogger(__name__)
    target_chat_id = chat_id or user.id
    trial_days = max(0, int(NEW_USER_TRIAL_DAYS))

    is_new = await adb.register_new_user_with_trial(
        user.id,
        user.username or "",
        user.full_name or "",
        trial_days=trial_days,
    )
    await adb.increment_usage(user.id)

    pending_ref_id = _pending_referrals.pop(user.id, None)

    if is_new and trial_days > 0 and not is_admin(user.id):
        log.info("[start] VIP %d hari diberikan ke user baru %s", trial_days, user.id)
        if menu_msg_id:
            try:
                welcome_text = build_menu_text(first_name, user.id)
                vip_note = (
                    "\n\n<b>[ HADIAH PENGGUNA BARU ]</b>\n"
                    f"<blockquote><b>[ STATUS: VIP {trial_days} HARI AKTIF ]</b>\n"
                    f"🎉 Selamat! Kamu mendapat akses <b>VIP {trial_days} Hari GRATIS</b> secara otomatis sebagai pengguna baru.\n\n"
                    "• Semua fitur premium sudah bisa digunakan\n"
                    "• Perpanjang atau dapatkan VIP Gratis via /referal</blockquote>"
                )
                keyboard = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("TUTORIAL", url=TUTORIAL_LINK, style="danger"),
                        InlineKeyboardButton("DEVELOPER", url=f"https://t.me/{ADMIN_CONTACT.lstrip('@')}", style="primary")
                    ]
                ])
                await bot.edit_message_text(
                    chat_id=target_chat_id,
                    message_id=menu_msg_id,
                    text=welcome_text + vip_note,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
            except Exception as e:
                log.warning("[start] Gagal edit notif VIP user baru %s: %s", user.id, e)

    if is_new:
        ref_id = None
        if ref_arg and ref_arg.startswith("ref_"):
            try:
                ref_id = int(ref_arg.replace("ref_", ""))
            except ValueError:
                ref_id = None
        elif pending_ref_id:
            ref_id = pending_ref_id

        if ref_id and ref_id != user.id:
            await adb.set_referrer(user.id, ref_id)
            points_added = await adb.add_referral_points(ref_id, 1)
            if points_added:
                pts = await adb.get_referral_points(ref_id)
                try:
                    await bot.send_message(
                        chat_id=ref_id,
                        text=(
                            "<b>Teman baru bergabung!</b>\n\n"
                            "Kamu berhasil mengundang teman baru dan mendapatkan <b>1 Poin</b>.\n"
                            f"• Saldo Poin: <b>{pts['referral_points']} Poin</b>\n"
                            f"• Total Akumulasi: <b>{pts['total_referral_points_earned']}/50 Poin</b>\n\n"
                            "Kumpulkan poin dan tukarkan dengan VIP gratis di menu /referal!"
                        ),
                        parse_mode="HTML"
                    )
                except Exception:
                    pass


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    first_name = user.first_name or "Kawan"
    chat_id = update.effective_chat.id

    # Hapus pesan command /start dari user agar chat bersih
    if update.message:
        try:
            await update.message.delete()
        except Exception:
            pass

    # Kirim fresh start menu secara bersih!
    sent_msg = await send_fresh_start_menu(context.bot, user.id, chat_id, first_name)
    # Snapshot msg_id SEKARANG (sebelum background task bisa pop _welcome_messages)
    new_menu_msg_id = sent_msg.message_id if sent_msg else None
    ref_arg = context.args[0] if context.args else None

    # ── Semua DB + cleanup di background ──────────────────────────────────────
    async def _bg():
        try:
            await process_new_user_onboarding(
                context.bot,
                user,
                first_name,
                new_menu_msg_id,
                ref_arg=ref_arg,
                chat_id=chat_id,
            )

            db.clear_session(user.id)
            try:
                from middleware.session import clear_user_dir_bg
                from handlers.cancel_helper import cancel_all
                cancel_all(user.id)
                clear_user_dir_bg(user.id)
            except Exception:
                pass
        except Exception as exc:
            logging.getLogger(__name__).error("[start] bg error: %s", exc)

    asyncio.create_task(_bg())


async def handle_back_to_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Callback query handler untuk kembali ke menu utama /start"""
    query = update.callback_query
    try:
        await query.answer()
    except Exception:
        pass

    user = query.from_user
    chat_id = query.message.chat_id
    first_name = user.first_name or "Kawan"

    # Bersihkan sesi lama secara menyeluruh
    db.clear_session(user.id)
    try:
        from middleware.session import clear_user_dir_bg
        from handlers.cancel_helper import cancel_all
        cancel_all(user.id)
        clear_user_dir_bg(user.id)
    except Exception:
        pass

    menu_text = build_menu_text(first_name, user.id)

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("TUTORIAL", url=TUTORIAL_LINK, style="danger"),
            InlineKeyboardButton("DEVELOPER", url=f"https://t.me/{ADMIN_CONTACT.lstrip('@')}", style="primary")
        ]
    ])

    # Coba edit pesan callback in-place agar transisi super smooth!
    edited_msg = None
    try:
        edited_msg = await query.edit_message_text(
            text=menu_text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
    except Exception as e:
        if "Message is not modified" in str(e):
            edited_msg = query.message
        else:
            logging.getLogger(__name__).warning("Gagal edit_message_text di back_to_start, fallback ke send: %s", e)
            try:
                await query.message.delete()
            except Exception:
                pass

    welcome_msg_id = edited_msg.message_id if edited_msg else None

    if not welcome_msg_id:
        # Fallback: Kirim ulang msg1
        msg1 = await context.bot.send_message(
            chat_id=chat_id,
            text=menu_text,
            parse_mode="HTML",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
        welcome_msg_id = msg1.message_id

    _welcome_messages.pop(user.id, None)
    register_welcome_messages(user.id, [welcome_msg_id])
    return welcome_msg_id
