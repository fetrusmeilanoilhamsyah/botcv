"""
handlers/vip_pakasir.py - Handler VIP dengan QRIS Dinamis (Kode Unik + Konfirmasi 1-Klik Admin) & Pakasir fallback
"""
import html
import io
import logging
import os
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from config import (
    ADMIN_IDS,
    MANUAL_QRIS_ENABLED,
    MANUAL_QRIS_EXPIRE_MINUTES,
    MANUAL_QRIS_MERCHANT,
    MANUAL_QRIS_STATIC,
    MANUAL_QRIS_UNIQUE_CODE,
    PAYMENT_NOTIFY_CHAT_ID,
    PAYMENT_NOTIFY_TOPIC_ID,
)
from database.db_async import adb
from middleware.auth import require_admin

logger = logging.getLogger(__name__)

_JAKARTA_TZ = timezone(timedelta(hours=7))

# --- Dependency checks ---
try:
    from core.qris import (
        extract_merchant_name,
        generate_dynamic_qris,
        generate_order_id as generate_manual_order_id,
        validate_qris,
    )
    _QRIS_LIB = True
except ImportError:
    logger.warning("[VIP] core.qris tidak tersedia")
    _QRIS_LIB = False

try:
    from core.pakasir import PakasirClient
    _PAKASIR_LIB = True
except ImportError:
    logger.warning("[VIP] core.pakasir tidak tersedia")
    _PAKASIR_LIB = False

try:
    from database.db_payments import (
        create_payment, get_payment, get_user_payments, update_payment_status,
        complete_payment_if_pending,
    )
    _PAYMENT_DB = True
except ImportError:
    logger.warning("[VIP] database.db_payments tidak tersedia, mode manual aktif")
    _PAYMENT_DB = False

try:
    import segno
    _SEGNO = True
except ImportError:
    _SEGNO = False

# --- Config ---
PAKASIR_ENABLED  = os.getenv("PAKASIR_ENABLED",  "false").lower() == "true"
PAKASIR_SLUG     = os.getenv("PAKASIR_SLUG",     "")
PAKASIR_API_KEY  = os.getenv("PAKASIR_API_KEY",  "")
PAKASIR_SANDBOX  = os.getenv("PAKASIR_SANDBOX",  "false").lower() == "true"
ADMIN_CONTACT    = os.getenv("ADMIN_CONTACT",    "@admin")

MANUAL_QRIS_MODE = (
    MANUAL_QRIS_ENABLED and _QRIS_LIB and _PAYMENT_DB
    and bool(MANUAL_QRIS_STATIC) and validate_qris(MANUAL_QRIS_STATIC)
)

if MANUAL_QRIS_ENABLED and MANUAL_QRIS_STATIC and _QRIS_LIB and not validate_qris(MANUAL_QRIS_STATIC):
    logger.error("[VIP] MANUAL_QRIS_STATIC tidak valid (CRC16/TLV gagal)! Mode QRIS manual dinonaktifkan.")

PAKASIR_QRIS_MODE = (
    PAKASIR_ENABLED and _PAKASIR_LIB and _PAYMENT_DB
    and bool(PAKASIR_SLUG) and bool(PAKASIR_API_KEY)
)

QRIS_ENABLED = MANUAL_QRIS_MODE or PAKASIR_QRIS_MODE

MERCHANT_NAME = (
    MANUAL_QRIS_MERCHANT
    or (extract_merchant_name(MANUAL_QRIS_STATIC) if MANUAL_QRIS_MODE else "Merchant QRIS")
)

# --- Paket ---
PAKET = [
    {"label": "2 Hari",    "days":  2, "price":  3_000},
    {"label": "1 Minggu",  "days":  7, "price":  8_000},
    {"label": "2 Minggu",  "days": 14, "price": 14_000},
    {"label": "3 Minggu",  "days": 21, "price": 20_000},
    {"label": "1 Bulan",   "days": 30, "price": 25_000},
    {"label": "365 Hari",  "days": 365, "price": 135_000},
]

_STATUS_EMOJI = {
    "completed":            "[SUKSES]",
    "pending":              "[PENDING]",
    "waiting_verification": "[VERIFIKASI]",
    "rejected":             "[DITOLAK]",
    "cancelled":            "[BATAL]",
    "expired":              "[EXPIRED]",
}


def _fmt_price(n: int) -> str:
    return f"Rp {int(n):,}".replace(",", ".")


def _pakasir() -> "PakasirClient":
    return PakasirClient(PAKASIR_SLUG, PAKASIR_API_KEY, PAKASIR_SANDBOX)


def _get_package(days: int):
    return next((p for p in PAKET if p["days"] == days), None)


def _format_user_label(user_id: int, username: str = "", full_name: str = "") -> str:
    safe_name = html.escape(full_name or "User")
    if username:
        safe_uname = html.escape(username.lstrip("@"))
        return f"<b>{safe_name}</b> (@{safe_uname})"
    return f"<b>{safe_name}</b> (tanpa username)"


def _build_admin_verify_text(payment: dict, user_label: str, time_wib: str) -> str:
    pkg = _get_package(payment["package_days"])
    pkg_label = pkg["label"] if pkg else f"{payment['package_days']} Hari"
    amount = int(payment["amount"])

    return (
        f"<b>[ KONFIRMASI BAYAR VIP ]</b>\n"
        f"<blockquote>• Order ID : <code>{html.escape(payment['order_id'])}</code>\n"
        f"• Pembeli  : {user_label}\n"
        f"• User ID  : <code>{payment['user_id']}</code>\n"
        f"• Paket    : <b>{pkg_label}</b>\n"
        f"• Total    : <b>{_fmt_price(amount)}</b> (<code>{amount}</code>)\n"
        f"• Waktu    : <code>{time_wib}</code></blockquote>\n"
        f"Cek mutasi QRIS untuk nominal <b>{_fmt_price(amount)}</b>, lalu pilih aksi:"
    )


def _build_admin_verify_kb(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("APPROVE VIP", callback_data=f"vip_admin_approve_{order_id}", style="success"),
            InlineKeyboardButton("TOLAK", callback_data=f"vip_admin_reject_{order_id}", style="danger"),
        ]
    ])


# ──────────────────────────────────────────────────────────────────────────────
# /vip
# ──────────────────────────────────────────────────────────────────────────────

async def cmd_vip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await adb.upsert_user(user.id, user.username or "", user.full_name or "")

    from handlers.start import transition_to_handler

    # Status VIP
    status_line = ""
    if await adb.is_member(user.id):
        expired_at = await adb.get_vip_expiry(user.id)
        if expired_at:
            exp = datetime.fromisoformat(expired_at)
            if exp.tzinfo is not None:
                exp = exp.replace(tzinfo=None)
            sisa = (exp - datetime.now()).days
            status_line = (
                f"• Status: VIP Aktif\n"
                f"• Limit : {exp.strftime('%d/%m/%Y')} ({sisa} hari lagi)\n"
            )
        else:
            status_line = "• Status: VIP Permanen\n"

    header_text = "<b>[ VIP MEMBER CV ]</b>\n"
    if status_line:
        header_text += f"<blockquote><b>Status VIP Anda:</b>\n{status_line}</blockquote>\n"
    else:
        header_text += "<blockquote>• Status: User Biasa (Non-VIP)</blockquote>\n"
    header_text += "\n"

    # Paket
    paket_lines = ""
    for p in PAKET:
        paket_lines += f"• {p['label']:<10} : <code>{_fmt_price(p['price'])}</code>\n"

    # Info pembayaran
    if MANUAL_QRIS_MODE:
        info = (
            f"<b>Metode Pembayaran:</b> QRIS ({html.escape(MERCHANT_NAME)})\n\n"
            f"Pilih paket di bawah untuk mendapatkan QRIS. Setelah transfer, tekan tombol <b>SUDAH BAYAR</b>.\n"
            f"Atau tukar kode promo melalui tombol <b>TUKAR KODE PROMO</b>."
        )
    elif PAKASIR_QRIS_MODE:
        mode = "SANDBOX" if PAKASIR_SANDBOX else "QRIS Otomatis"
        info = (
            f"<b>Metode Pembayaran:</b> {mode}\n\n"
            f"Silakan pilih paket pada tombol di bawah untuk membayar otomatis via QRIS.\n"
            f"Atau jika Anda memiliki kode promo, ketuk tombol <b>TUKAR KODE PROMO</b> di bawah."
        )
    else:
        info = (
            f"<b>Metode Pembayaran:</b> Manual\n\n"
            f"Silakan hubungi {ADMIN_CONTACT} untuk proses aktivasi paket Anda.\n"
            f"Atau jika Anda memiliki kode promo, ketuk tombol <b>TUKAR KODE PROMO</b> di bawah."
        )

    # Keyboard
    if QRIS_ENABLED:
        rows = [
            [
                InlineKeyboardButton("2 HARI — 3K", callback_data="buy_vip_2", style="primary"),
                InlineKeyboardButton("1 MINGGU — 8K", callback_data="buy_vip_7", style="primary")
            ],
            [
                InlineKeyboardButton("2 MINGGU — 14K", callback_data="buy_vip_14", style="primary"),
                InlineKeyboardButton("3 MINGGU — 20K", callback_data="buy_vip_21", style="primary")
            ],
            [
                InlineKeyboardButton("1 BULAN — 25K", callback_data="buy_vip_30", style="primary"),
                InlineKeyboardButton("365 HARI — 135K", callback_data="buy_vip_365", style="primary")
            ],
            [InlineKeyboardButton("TUKAR KODE PROMO", callback_data="vip_redeem_code", style="primary")],
            [InlineKeyboardButton("RIWAYAT PEMBAYARAN", callback_data="vip_history", style="success")],
            [InlineKeyboardButton("KEMBALI KE MENU", callback_data="back_to_start", style="danger")]
        ]
    else:
        rows = [
            [InlineKeyboardButton("TUKAR KODE PROMO", callback_data="vip_redeem_code", style="primary")],
            [InlineKeyboardButton("HUBUNGI ADMIN", url=f"https://t.me/{ADMIN_CONTACT.lstrip('@')}")],
            [InlineKeyboardButton("KEMBALI KE MENU", callback_data="back_to_start", style="danger")]
        ]

    text = f"{header_text}<b>[ DAFTAR HARGA PAKET ]</b>\n<blockquote>{paket_lines}</blockquote>\n{info}"
    await transition_to_handler(
        context.bot,
        user.id,
        update.effective_chat.id,
        text,
        reply_markup=InlineKeyboardMarkup(rows),
        update=update
    )


# ──────────────────────────────────────────────────────────────────────────────
# Callback: buy_vip_{days}
# ──────────────────────────────────────────────────────────────────────────────

async def handle_buy_vip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    user = query.from_user

    try:
        days = int(query.data.split("_")[-1])
    except ValueError:
        await query.edit_message_text("Paket tidak valid.")
        return

    package = _get_package(days)
    if not package:
        await query.edit_message_text("Paket tidak ditemukan.")
        return

    if not QRIS_ENABLED:
        await query.edit_message_text(
            f"Pembayaran QRIS sedang tidak tersedia.\n"
            f"Hubungi {ADMIN_CONTACT} untuk aktivasi manual."
        )
        return

    # ── Guard: cek apakah user punya order menunggu verifikasi atau pending ──
    existing = await adb.get_user_payments(user.id, limit=5)

    waiting = next((p for p in existing if p["status"] == "waiting_verification"), None)
    if waiting:
        pkg_w = _get_package(waiting["package_days"])
        label_w = pkg_w["label"] if pkg_w else f"{waiting['package_days']} hari"
        kb_waiting = InlineKeyboardMarkup([
            [InlineKeyboardButton("RIWAYAT PEMBAYARAN", callback_data="vip_history", style="primary")],
            [InlineKeyboardButton("KEMBALI KE MENU", callback_data="back_to_start", style="danger")],
        ])
        await query.edit_message_text(
            f"<b>[ MENUNGGU VERIFIKASI ADMIN ]</b>\n"
            f"<blockquote>• Paket    : <b>{label_w}</b>\n"
            f"• Total    : Rp <code>{int(waiting['amount'])}</code>\n"
            f"• Order ID : <code>{waiting['order_id']}</code></blockquote>\n"
            f"Pembayaran Anda sedang dicek admin. VIP aktif otomatis setelah disetujui.",
            parse_mode="HTML",
            reply_markup=kb_waiting,
        )
        return

    pending = next((p for p in existing if p["status"] == "pending"), None)
    if pending:
        pkg_pending = _get_package(pending["package_days"])
        label_pending = pkg_pending["label"] if pkg_pending else f"{pending['package_days']} hari"
        if pending.get("payment_method") == "qris_manual" or MANUAL_QRIS_MODE:
            kb_existing = InlineKeyboardMarkup([
                [InlineKeyboardButton("SUDAH BAYAR", callback_data=f"confirm_paid_{pending['order_id']}", style="success")],
                [InlineKeyboardButton("BATALKAN", callback_data=f"cancel_payment_{pending['order_id']}", style="danger")],
            ])
        else:
            kb_existing = InlineKeyboardMarkup([
                [InlineKeyboardButton("CEK STATUS PEMBAYARAN", callback_data=f"check_payment_{pending['order_id']}", style="success")],
                [InlineKeyboardButton("BATALKAN", callback_data=f"cancel_payment_{pending['order_id']}", style="danger")],
            ])
        await query.edit_message_text(
            f"<b>[ TRANSAKSI TERTUNDA ]</b>\n"
            f"<blockquote>• Paket    : <b>{label_pending}</b>\n"
            f"• Total    : Rp <code>{int(pending['amount'])}</code>\n"
            f"• Order ID : <code>{pending['order_id']}</code></blockquote>\n"
            f"Tekan <b>SUDAH BAYAR</b> jika sudah transfer, atau <b>BATALKAN</b> untuk buat baru.",
            parse_mode="HTML",
            reply_markup=kb_existing,
        )
        return

    # ── Branch 1: QRIS Manual Dinamis (Kode Unik + Tombol Sudah Bayar) ───────
    if MANUAL_QRIS_MODE:
        await _create_manual_qris_order(query, context, user, package, days)
        return

    # ── Branch 2: Legacy Pakasir API v2 ──────────────────────────────────────
    await _create_pakasir_order(query, context, user, package, days)


async def _create_manual_qris_order(query, context, user, package: dict, days: int):
    order_id = generate_manual_order_id(user.id)
    base_price = package["price"]

    msg = await query.edit_message_text(
        "<blockquote><b>[ SYSTEM: GENERATING QRIS ]</b>\nSedang membuat kode pembayaran QRIS...</blockquote>",
        parse_mode="HTML",
    )

    exp_dt_jakarta = datetime.now(_JAKARTA_TZ) + timedelta(minutes=MANUAL_QRIS_EXPIRE_MINUTES)
    exp_iso = exp_dt_jakarta.isoformat()

    # ATOMIC: cek existing + alokasi kode unik + generate QRIS + INSERT dalam 1 lock & transaksi
    res = await adb.create_manual_qris_payment_atomic(
        user_id=user.id,
        order_id=order_id,
        base_amount=base_price,
        package_days=days,
        static_qris=MANUAL_QRIS_STATIC,
        expired_at=exp_iso,
        use_unique_code=MANUAL_QRIS_UNIQUE_CODE,
    )

    if not res.get("ok"):
        if res.get("reason") == "existing":
            existing_order = res["existing"]
            pkg_ex = _get_package(existing_order["package_days"])
            label_ex = pkg_ex["label"] if pkg_ex else f"{existing_order['package_days']} hari"
            if existing_order["status"] == "waiting_verification":
                kb_ex = InlineKeyboardMarkup([
                    [InlineKeyboardButton("RIWAYAT PEMBAYARAN", callback_data="vip_history", style="primary")],
                    [InlineKeyboardButton("KEMBALI KE MENU", callback_data="back_to_start", style="danger")],
                ])
                await msg.edit_text(
                    f"<b>[ MENUNGGU VERIFIKASI ADMIN ]</b>\n"
                    f"<blockquote>• Paket    : <b>{label_ex}</b>\n"
                    f"• Total    : Rp <code>{int(existing_order['amount'])}</code>\n"
                    f"• Order ID : <code>{existing_order['order_id']}</code></blockquote>\n"
                    f"Pembayaran Anda sedang dicek admin. VIP aktif otomatis setelah disetujui.",
                    parse_mode="HTML",
                    reply_markup=kb_ex,
                )
            else:
                kb_ex = InlineKeyboardMarkup([
                    [InlineKeyboardButton("SUDAH BAYAR", callback_data=f"confirm_paid_{existing_order['order_id']}", style="success")],
                    [InlineKeyboardButton("BATALKAN", callback_data=f"cancel_payment_{existing_order['order_id']}", style="danger")],
                ])
                await msg.edit_text(
                    f"<b>[ TRANSAKSI TERTUNDA ]</b>\n"
                    f"<blockquote>• Paket    : <b>{label_ex}</b>\n"
                    f"• Total    : Rp <code>{int(existing_order['amount'])}</code>\n"
                    f"• Order ID : <code>{existing_order['order_id']}</code></blockquote>\n"
                    f"Tekan <b>SUDAH BAYAR</b> jika sudah transfer, atau <b>BATALKAN</b> untuk buat baru.",
                    parse_mode="HTML",
                    reply_markup=kb_ex,
                )
            return

        if res.get("reason") == "qris_error":
            await msg.edit_text(f"Gagal membuat QRIS. Silakan coba lagi atau hubungi {ADMIN_CONTACT}.")
        else:
            await msg.edit_text("Error menyimpan data transaksi. Silakan coba lagi.")
        return

    total_amount = res["amount"]
    qr_string = res["qr_string"]

    # Tampilan bersih & mudah diakses: hanya Nama QRIS, Total (ketuk untuk salin), Order ID
    caption = (
        f"<b>[ PEMBAYARAN QRIS ]</b>\n"
        f"<blockquote>• Nama QRIS : <b>{html.escape(MERCHANT_NAME)}</b>\n"
        f"• Total     : Rp <code>{total_amount}</code>\n"
        f"• Order ID  : <code>{order_id}</code></blockquote>"
    )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("SUDAH BAYAR", callback_data=f"confirm_paid_{order_id}", style="success")],
        [InlineKeyboardButton("BATALKAN", callback_data=f"cancel_payment_{order_id}", style="danger")],
    ])

    qr_chat_id, qr_message_id = await _send_qr_photo_or_fallback(
        context.bot, user.id, msg, qr_string, caption, kb
    )
    await adb.update_payment_qr_message(order_id, qr_chat_id, qr_message_id)


async def _create_pakasir_order(query, context, user, package: dict, days: int):
    client = _pakasir()
    order_id = client.generate_order_id(user.id, days)

    msg = await query.edit_message_text(
        "<blockquote><b>[ SYSTEM: GENERATING QRIS ]</b>\nSedang membuat kode pembayaran QRIS...</blockquote>",
        parse_mode="HTML"
    )

    payment = await client.create_transaction(
        order_id=order_id, amount=package["price"], method="qris"
    )

    if not payment:
        await msg.edit_text(
            f"Gagal membuat pembayaran. Coba lagi atau hubungi {ADMIN_CONTACT}."
        )
        return

    original_amount = package["price"]
    total_payment   = payment.get("total_payment", original_amount)
    txn_id          = payment.get("txn_id")
    qr_string       = payment.get("qr_string", "")

    saved = await adb.create_payment(
        user_id=user.id,
        order_id=order_id,
        amount=original_amount,
        package_days=days,
        payment_number=qr_string,
        expired_at=payment.get("expired_at"),
        txn_id=txn_id,
        payment_method="qris",
    )

    if not saved:
        logger.error("[VIP] Gagal simpan ke DB: %s", order_id)
        if txn_id:
            await client.cancel_transaction(txn_id)
        await msg.edit_text("Error menyimpan data. Silakan coba lagi.")
        return

    try:
        exp_dt_jakarta = datetime.now(_JAKARTA_TZ) + timedelta(minutes=MANUAL_QRIS_EXPIRE_MINUTES)
        exp_text = f"{exp_dt_jakarta.strftime('%d/%m/%Y %H:%M')} WIB ({MANUAL_QRIS_EXPIRE_MINUTES} Menit)"
    except Exception:
        exp_text = f"{MANUAL_QRIS_EXPIRE_MINUTES} menit"

    caption = (
        f"<b>[ QRIS PAYMENT INVOICE ]</b>\n"
        f"<blockquote>• Paket: <b>{package['label']}</b>\n"
        f"• Total: <code>{_fmt_price(total_payment)}</code>\n"
        f"• Limit: <code>{exp_text}</code>\n"
        f"• Order: <code>{order_id}</code></blockquote>\n"
        f"Scan QRIS di atas untuk proses aktivasi otomatis."
    )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("CEK STATUS PEMBAYARAN", callback_data=f"check_payment_{order_id}", style="success")],
        [InlineKeyboardButton("BATALKAN PEMBAYARAN", callback_data=f"cancel_payment_{order_id}", style="danger")],
    ])

    qr_chat_id, qr_message_id = await _send_qr_photo_or_fallback(
        context.bot, user.id, msg, qr_string, caption, kb
    )
    await adb.update_payment_qr_message(order_id, qr_chat_id, qr_message_id)


async def _send_qr_photo_or_fallback(bot, user_id: int, loading_msg, qr_string: str, caption: str, kb):
    """Render gambar QR PNG langsung di RAM (BytesIO — 0 byte disk) lalu kirim ke user."""
    qr_chat_id = None
    qr_message_id = None

    if _SEGNO and qr_string:
        try:
            qr = segno.make(qr_string)
            buf = io.BytesIO()
            qr.save(buf, kind="png", scale=8, border=2)
            buf.seek(0)
            sent = await bot.send_photo(
                chat_id=user_id, photo=buf, caption=caption, parse_mode="HTML", reply_markup=kb
            )
            try:
                await loading_msg.delete()
            except Exception as e:
                logger.debug("[VIP] Gagal hapus loading message: %s", e)
            from handlers.start import _welcome_messages
            _welcome_messages.pop(user_id, None)
            qr_chat_id = sent.chat_id
            qr_message_id = sent.message_id
        except Exception as exc:
            logger.warning("[VIP] Gagal render QR image: %s", exc)

    if qr_message_id is None:
        try:
            sent = await loading_msg.edit_text(
                f"{caption}\n\nQRIS String:\n<code>{qr_string}</code>",
                parse_mode="HTML",
                reply_markup=kb,
            )
        except Exception as exc:
            logger.warning("[VIP] Fallback edit_text gagal, kirim pesan baru: %s", exc)
            sent = await bot.send_message(
                chat_id=user_id,
                text=f"{caption}\n\nQRIS String:\n<code>{qr_string}</code>",
                parse_mode="HTML",
                reply_markup=kb,
            )
        qr_chat_id = sent.chat_id
        qr_message_id = sent.message_id

    return qr_chat_id, qr_message_id


# ──────────────────────────────────────────────────────────────────────────────
# Callback: confirm_paid_{order_id} (Tombol "SUDAH BAYAR" — tanpa upload media)
# ──────────────────────────────────────────────────────────────────────────────

async def handle_confirm_paid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    User klik tombol SUDAH BAYAR -> langsung pindahkan order ke waiting_verification
    dan kirim notifikasi teks ringan ke admin (0 upload media, 0 byte disk VPS).
    """
    query = update.callback_query
    user = query.from_user
    chat_id = query.message.chat_id
    order_id = query.data.removeprefix("confirm_paid_")

    await adb.upsert_user(user.id, user.username or "", user.full_name or "")

    payment = await adb.get_payment(order_id)
    if not payment:
        await query.answer("Pembayaran tidak ditemukan.", show_alert=True)
        return

    if payment["user_id"] != user.id:
        await query.answer("Bukan pembayaran Anda.", show_alert=True)
        return

    status = payment["status"]
    if status == "waiting_verification":
        await query.answer("Konfirmasi sudah dikirim. Mohon tunggu verifikasi admin.", show_alert=True)
        return
    if status == "completed":
        await query.answer("Pembayaran ini sudah selesai dan VIP sudah aktif!", show_alert=True)
        return
    if status != "pending":
        await query.answer(f"Pembayaran sudah berstatus '{status}'.", show_alert=True)
        await _delete_qr_message(context.bot, payment)
        try:
            await query.message.delete()
        except Exception:
            pass
        return

    # ATOMIC: pending -> waiting_verification (tidak akan ter-expire saat menunggu admin)
    marked = await adb.mark_payment_waiting_verification(order_id, user.id, proof_ref=None)
    if not marked:
        await query.answer("Batas waktu pembayaran sudah habis. Silakan buat order baru di /vip.", show_alert=True)
        return

    await query.answer("Konfirmasi diterima! Sedang dicek admin.")

    # Hapus pesan QR lama agar chat bersih
    await _delete_qr_message(context.bot, payment)
    try:
        await query.message.delete()
    except Exception:
        pass

    # Kirim notifikasi teks ringan ke grup khusus payment (atau fallback ke DM ADMIN_IDS)
    time_wib = datetime.now(_JAKARTA_TZ).strftime("%d/%m/%Y %H:%M WIB")
    user_label = _format_user_label(user.id, user.username or "", user.full_name or "")
    admin_text = _build_admin_verify_text(payment, user_label, time_wib)
    admin_kb = _build_admin_verify_kb(order_id)

    sent_to_admin = 0
    if PAYMENT_NOTIFY_CHAT_ID:
        try:
            send_kwargs = {
                "chat_id": PAYMENT_NOTIFY_CHAT_ID,
                "text": admin_text,
                "parse_mode": "HTML",
                "reply_markup": admin_kb,
            }
            if PAYMENT_NOTIFY_TOPIC_ID:
                send_kwargs["message_thread_id"] = PAYMENT_NOTIFY_TOPIC_ID
            await context.bot.send_message(**send_kwargs)
            sent_to_admin += 1
        except Exception as exc:
            logger.error(
                "[VIP] Gagal kirim notif konfirmasi %s ke grup payment %s: %s (fallback ke DM admin)",
                order_id, PAYMENT_NOTIFY_CHAT_ID, exc,
            )

    if sent_to_admin == 0:
        for admin_id in ADMIN_IDS:
            if not admin_id:
                continue
            try:
                await context.bot.send_message(
                    chat_id=admin_id,
                    text=admin_text,
                    parse_mode="HTML",
                    reply_markup=admin_kb,
                )
                sent_to_admin += 1
            except Exception as exc:
                logger.error("[VIP] Gagal kirim notif konfirmasi %s ke admin %s: %s", order_id, admin_id, exc)

    if sent_to_admin == 0:
        logger.error("[VIP] Tidak ada target admin/grup yang berhasil menerima konfirmasi order %s!", order_id)

    pkg = _get_package(payment["package_days"])
    pkg_label = pkg["label"] if pkg else f"{payment['package_days']} Hari"

    waiting_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"<b>[ MENUNGGU VERIFIKASI ]</b>\n"
            f"<blockquote>• Paket    : <b>{pkg_label}</b>\n"
            f"• Total    : Rp <code>{int(payment['amount'])}</code>\n"
            f"• Order ID : <code>{order_id}</code></blockquote>\n"
            f"Konfirmasi pembayaran diterima. VIP akan aktif otomatis setelah dicek admin."
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("KEMBALI KE MENU", callback_data="back_to_start", style="primary")]
        ]),
    )
    # Simpan message_id pesan status ini agar bisa di-edit in-place saat di-approve/tolak (anti numpuk)
    from handlers.start import register_welcome_messages
    register_welcome_messages(user.id, [waiting_msg.message_id])
    await adb.update_payment_qr_message(order_id, waiting_msg.chat_id, waiting_msg.message_id)


async def _edit_or_send_buyer_status(bot, payment: dict, buyer_id: int, text: str, reply_markup) -> bool:
    """
    Edit pesan [ MENUNGGU VERIFIKASI ] milik pembeli secara in-place agar chat tidak menumpuk.
    Fallback ke send_message hanya jika pesan lama sudah terhapus/berupa foto.
    """
    from handlers.start import _welcome_messages, register_welcome_messages

    candidates = []
    saved_msg_id = payment.get("qr_message_id")
    saved_chat_id = payment.get("qr_chat_id") or buyer_id
    if saved_msg_id:
        candidates.append((saved_chat_id, saved_msg_id))

    welcome_ids = _welcome_messages.get(buyer_id, [])
    if welcome_ids and welcome_ids[0] != saved_msg_id:
        candidates.append((buyer_id, welcome_ids[0]))

    for target_chat_id, target_msg_id in candidates:
        try:
            await bot.edit_message_text(
                chat_id=target_chat_id,
                message_id=target_msg_id,
                text=text,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
            register_welcome_messages(buyer_id, [target_msg_id])
            return True
        except Exception as exc:
            if "Message is not modified" in str(exc):
                register_welcome_messages(buyer_id, [target_msg_id])
                return True
            logger.debug("[VIP] Gagal edit pesan status buyer %s (msg=%s): %s", buyer_id, target_msg_id, exc)

    # Jika pesan lama berupa foto QR / tidak bisa diedit, hapus dulu sebelum kirim baru
    await _delete_qr_message(bot, payment)
    try:
        sent = await bot.send_message(
            chat_id=buyer_id,
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )
        register_welcome_messages(buyer_id, [sent.message_id])
        await adb.update_payment_qr_message(payment["order_id"], sent.chat_id, sent.message_id)
        return True
    except Exception as exc:
        logger.warning("[VIP] Gagal kirim notif status ke user %s: %s", buyer_id, exc)
        return False


# ──────────────────────────────────────────────────────────────────────────────
# Admin 1-Klik Approve / Reject & /pendingvip
# ──────────────────────────────────────────────────────────────────────────────

async def handle_admin_approve_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin klik 1 tombol APPROVE VIP -> aktifkan VIP & beri tahu pembeli secara otomatis."""
    query = update.callback_query
    admin = query.from_user

    if admin.id not in ADMIN_IDS:
        await query.answer("Akses ditolak.", show_alert=True)
        return

    order_id = query.data.removeprefix("vip_admin_approve_")
    payment = await adb.get_payment(order_id)
    if not payment:
        await query.answer("Order tidak ditemukan di database.", show_alert=True)
        return

    was_updated = await adb.approve_payment_if_waiting(order_id, datetime.now().isoformat())
    if not was_updated:
        await query.answer(
            f"Order ini sudah diproses sebelumnya (status: {payment['status']}).",
            show_alert=True,
        )
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    # Aktifkan VIP user
    buyer_id = payment["user_id"]
    days = payment["package_days"]
    user_row = await adb.get_user(buyer_id)
    full_name = dict(user_row).get("full_name", "") if user_row else ""
    await adb.set_member_vip(user_id=buyer_id, days=days, full_name=full_name)

    # Ambil expiry terbaru untuk info ke pembeli
    expiry_str = "-"
    try:
        raw_exp = await adb.get_vip_expiry(buyer_id)
        if raw_exp:
            exp_dt = datetime.fromisoformat(raw_exp.replace("Z", "+00:00"))
            expiry_str = exp_dt.strftime("%d/%m/%Y %H:%M") + " WIB"
        else:
            expiry_str = "Permanen"
    except Exception:
        expiry_str = f"{days} hari dari sekarang"

    pkg = _get_package(days)
    pkg_label = pkg["label"] if pkg else f"{days} Hari"

    # Edit pesan [ MENUNGGU VERIFIKASI ] di atas secara in-place (anti numpuk)
    approve_text = (
        f"<b>[ PEMBAYARAN DISETUJUI — VIP AKTIF! ]</b>\n"
        f"<blockquote>• Order ID   : <code>{order_id}</code>\n"
        f"• Paket      : <b>{pkg_label}</b>\n"
        f"• Total      : <code>{_fmt_price(payment['amount'])}</code>\n"
        f"• Aktif s/d  : <code>{expiry_str}</code></blockquote>\n"
        f"Terima kasih! Semua fitur VIP kini sudah aktif di akun Anda."
    )
    approve_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("BUKA MENU UTAMA", callback_data="back_to_start", style="success")]
    ])
    buyer_notified = await _edit_or_send_buyer_status(
        context.bot, payment, buyer_id, approve_text, approve_kb
    )

    admin_tag = f"@{html.escape(admin.username)}" if admin.username else html.escape(admin.full_name or str(admin.id))
    now_wib = datetime.now(_JAKARTA_TZ).strftime("%d/%m/%Y %H:%M WIB")
    notif_note = "" if buyer_notified else "\n<i>(Catatan: gagal kirim pesan ke pembeli — mungkin bot diblokir)</i>"
    status_footer = f"\n\n<b>[STATUS: DISETUJUI]</b> oleh {admin_tag} ({now_wib}){notif_note}"

    await _finalize_admin_message(query, status_footer)
    await query.answer(f"VIP {pkg_label} berhasil diaktifkan untuk user {buyer_id}!", show_alert=True)


async def handle_admin_reject_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin klik tombol TOLAK -> tandai rejected & beri tahu pembeli."""
    query = update.callback_query
    admin = query.from_user

    if admin.id not in ADMIN_IDS:
        await query.answer("Akses ditolak.", show_alert=True)
        return

    order_id = query.data.removeprefix("vip_admin_reject_")
    payment = await adb.get_payment(order_id)
    if not payment:
        await query.answer("Order tidak ditemukan di database.", show_alert=True)
        return

    was_updated = await adb.reject_payment_if_waiting(order_id)
    if not was_updated:
        await query.answer(
            f"Order ini sudah diproses sebelumnya (status: {payment['status']}).",
            show_alert=True,
        )
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    buyer_id = payment["user_id"]
    reject_text = (
        f"<b>[ PEMBAYARAN DITOLAK ]</b>\n"
        f"<blockquote>• Order ID : <code>{order_id}</code>\n"
        f"• Total    : Rp <code>{int(payment['amount'])}</code></blockquote>\n"
        f"Dana belum terdeteksi masuk atau nominal tidak sesuai.\n"
        f"Jika sudah transfer, hubungi {ADMIN_CONTACT} dengan menyertakan Order ID di atas."
    )
    reject_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("COBA BELI LAGI", callback_data="show_vip_menu", style="primary")],
        [InlineKeyboardButton("MENU UTAMA", callback_data="back_to_start", style="danger")],
    ])
    await _edit_or_send_buyer_status(context.bot, payment, buyer_id, reject_text, reject_kb)

    admin_tag = f"@{html.escape(admin.username)}" if admin.username else html.escape(admin.full_name or str(admin.id))
    now_wib = datetime.now(_JAKARTA_TZ).strftime("%d/%m/%Y %H:%M WIB")
    status_footer = f"\n\n<b>[STATUS: DITOLAK]</b> oleh {admin_tag} ({now_wib})"

    await _finalize_admin_message(query, status_footer)
    await query.answer(f"Order {order_id} telah ditolak.", show_alert=True)


async def _finalize_admin_message(query, status_footer: str):
    """Perbarui teks/caption pesan verifikasi admin dan hapus tombol Approve/Tolak."""
    msg = query.message
    if not msg:
        return
    try:
        if msg.caption is not None:
            new_caption = (msg.caption_html + status_footer)[:1020]
            await query.edit_message_caption(caption=new_caption, parse_mode="HTML", reply_markup=None)
        elif msg.text is not None:
            new_text = (msg.text_html + status_footer)[:4000]
            await query.edit_message_text(text=new_text, parse_mode="HTML", reply_markup=None)
        else:
            await query.edit_message_reply_markup(reply_markup=None)
    except Exception as exc:
        logger.debug("[VIP] Gagal update pesan admin: %s", exc)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass


async def cmd_pending_vip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Perintah admin /pendingvip untuk melihat ulang semua pembayaran yang menunggu verifikasi."""
    if not await require_admin(update, context):
        return

    from handlers.start import transition_to_handler

    waiting_list = await adb.get_waiting_payments(limit=10)
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    is_cb = bool(update.callback_query)

    back_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("KEMBALI", callback_data="admin_panel_menu" if is_cb else "back_to_start", style="danger")]
    ])

    if not waiting_list:
        empty_text = (
            "<b>[ ANTRIAN VERIFIKASI VIP ]</b>\n"
            "<blockquote>Tidak ada pembayaran yang sedang menunggu verifikasi.</blockquote>"
        )
        if is_cb:
            try:
                await update.callback_query.edit_message_text(empty_text, parse_mode="HTML", reply_markup=back_kb)
                return
            except Exception:
                pass
        await transition_to_handler(context.bot, user_id, chat_id, empty_text, reply_markup=back_kb, update=update)
        return

    header_text = (
        f"<b>[ ANTRIAN VERIFIKASI VIP ]</b>\n"
        f"<blockquote>Ditemukan <b>{len(waiting_list)}</b> pembayaran menunggu verifikasi:</blockquote>"
    )
    if is_cb:
        try:
            await update.callback_query.edit_message_text(header_text, parse_mode="HTML", reply_markup=back_kb)
        except Exception:
            await transition_to_handler(context.bot, user_id, chat_id, header_text, reply_markup=back_kb, update=update)
    else:
        await transition_to_handler(context.bot, user_id, chat_id, header_text, reply_markup=back_kb, update=update)

    for p in waiting_list:
        user_label = _format_user_label(p["user_id"], p.get("username") or "", p.get("full_name") or "")
        created_txt = p.get("created_at") or "-"
        text = _build_admin_verify_text(p, user_label, created_txt)
        kb = _build_admin_verify_kb(p["order_id"])
        await context.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=kb)


async def cmd_chatid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Perintah khusus admin (/chatid) untuk melihat Chat ID & Topic ID grup saat setup."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or user.id not in ADMIN_IDS:
        return

    thread_id = getattr(update.message, "message_thread_id", None) if update.message else None
    title = html.escape(chat.title or chat.full_name or "-")
    topic_line = f"\n• Topic ID : <code>{thread_id}</code>" if thread_id else ""
    await context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"<b>[ INFO CHAT ]</b>\n"
            f"<blockquote>• Nama     : <b>{title}</b>\n"
            f"• Tipe     : <code>{chat.type}</code>\n"
            f"• Chat ID  : <code>{chat.id}</code>{topic_line}</blockquote>"
        ),
        parse_mode="HTML",
        **({"message_thread_id": thread_id} if thread_id else {}),
    )


# ──────────────────────────────────────────────────────────────────────────────
# Callback: check_payment_{order_id} (Legacy Pakasir)
# ──────────────────────────────────────────────────────────────────────────────

async def handle_check_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    chat_id = query.message.chat_id
    order_id = query.data.removeprefix("check_payment_")

    try:
        payment = await adb.get_payment(order_id)
        if not payment:
            await query.answer("Pembayaran tidak ditemukan.", show_alert=True)
            return

        if payment["user_id"] != user.id:
            await query.answer("Bukan pembayaran Anda.", show_alert=True)
            return

        if payment["status"] == "expired":
            await query.answer("Pembayaran ini sudah kedaluwarsa.", show_alert=True)
            await _delete_qr_message(context.bot, payment)
            try:
                await query.message.delete()
            except Exception:
                pass
            from handlers.start import send_fresh_start_menu
            await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
            return

        if payment["status"] == "completed":
            await query.answer(f"Pembayaran sudah selesai. VIP aktif {payment['package_days']} hari!", show_alert=True)
            await _delete_qr_message(context.bot, payment)
            try:
                await query.message.delete()
            except Exception:
                pass
            from handlers.start import send_fresh_start_menu
            await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
            return

        if payment["status"] == "waiting_verification":
            await query.answer("Pembayaran sedang diverifikasi admin. Harap tunggu.", show_alert=True)
            return

        if payment.get("payment_method") == "qris_manual" or not PAKASIR_QRIS_MODE:
            await query.answer("Tekan tombol 'SUDAH BAYAR' setelah transfer ya.", show_alert=True)
            return

        txn = None
        txn_id = payment.get("txn_id")
        if txn_id:
            txn = await _pakasir().get_transaction_status(txn_id=txn_id)
        else:
            logger.warning("[VIP] check_payment: txn_id tidak ada untuk order %s (transaksi lama)", order_id)

        if txn and txn.get("status") == "completed":
            was_updated = await adb.complete_payment_if_pending(order_id, datetime.now().isoformat())
            if was_updated:
                user_row = await adb.get_user(payment["user_id"])
                full_name = dict(user_row).get("full_name", "") if user_row else ""
                await adb.set_member_vip(user_id=payment["user_id"], days=payment["package_days"], full_name=full_name)
                await _delete_qr_message(context.bot, payment)
                try:
                    await query.message.delete()
                except Exception:
                    pass
                await query.answer(f"Pembayaran berhasil! Paket VIP {payment['package_days']} hari telah aktif.", show_alert=True)
                from handlers.start import send_fresh_start_menu
                await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
            else:
                await query.answer(f"Pembayaran sudah dikonfirmasi. VIP aktif {payment['package_days']} hari!", show_alert=True)
                await _delete_qr_message(context.bot, payment)
                try:
                    await query.message.delete()
                except Exception:
                    pass
                from handlers.start import send_fresh_start_menu
                await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
        else:
            await query.answer("Pembayaran belum diterima. Silakan scan QRIS di atas.", show_alert=True)

    except Exception as exc:
        logger.error("[VIP] check_payment error: %s", exc, exc_info=True)
        await query.answer("Gagal mengecek status. Silakan coba lagi.", show_alert=True)


# ──────────────────────────────────────────────────────────────────────────────
# Callback: cancel_payment_{order_id}
# ──────────────────────────────────────────────────────────────────────────────

async def handle_cancel_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    chat_id = query.message.chat_id
    order_id = query.data.removeprefix("cancel_payment_")

    try:
        payment = await adb.get_payment(order_id)
        if not payment:
            await query.answer("Pembayaran tidak ditemukan.", show_alert=True)
            return

        if payment["user_id"] != user.id:
            await query.answer("Bukan pembayaran Anda.", show_alert=True)
            return

        if payment["status"] == "expired":
            await query.answer("Pembayaran ini sudah kedaluwarsa.", show_alert=True)
            await _delete_qr_message(context.bot, payment)
            try:
                await query.message.delete()
            except Exception:
                pass
            from handlers.start import send_fresh_start_menu
            await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
            return

        if payment["status"] != "pending":
            await query.answer(f"Pembayaran sudah berstatus '{payment['status']}', tidak bisa dibatalkan.", show_alert=True)
            await _delete_qr_message(context.bot, payment)
            try:
                await query.message.delete()
            except Exception:
                pass
            from handlers.start import send_fresh_start_menu
            await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
            return

        is_manual_order = payment.get("payment_method") == "qris_manual" or not PAKASIR_QRIS_MODE
        txn_id = payment.get("txn_id")
        if is_manual_order or not txn_id:
            # ATOMIC: hanya batalkan jika status masih 'pending' (cegah menimpa waiting_verification/completed)
            cancelled = await adb.cancel_payment_if_pending(order_id, user.id)
            await _delete_qr_message(context.bot, payment)
            try:
                await query.message.delete()
            except Exception:
                pass
            if cancelled:
                await query.answer("Pembayaran berhasil dibatalkan.", show_alert=True)
            else:
                await query.answer("Pembayaran sudah diproses sebelumnya dan tidak bisa dibatalkan.", show_alert=True)
            from handlers.start import send_fresh_start_menu
            await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
            return

        ok = await _pakasir().cancel_transaction(txn_id)
        if ok:
            await adb.cancel_payment_if_pending(order_id, user.id)
            await _delete_qr_message(context.bot, payment)
            try:
                await query.message.delete()
            except Exception:
                pass
            await query.answer("Pembayaran berhasil dibatalkan.", show_alert=True)
            from handlers.start import send_fresh_start_menu
            await send_fresh_start_menu(context.bot, user.id, chat_id, user.first_name or "Kawan")
        else:
            await query.answer("Gagal membatalkan pembayaran. Silakan hubungi admin.", show_alert=True)

    except Exception as exc:
        logger.error("[VIP] cancel_payment error: %s", exc, exc_info=True)
        await query.answer("Terjadi kesalahan. Silakan coba lagi.", show_alert=True)


# ──────────────────────────────────────────────────────────────────────────────
# Callback: vip_history
# ──────────────────────────────────────────────────────────────────────────────
async def handle_vip_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    user    = query.from_user
    chat_id = query.message.chat_id

    back_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("KEMBALI KE MENU", callback_data="back_to_start", style="danger")]
    ])

    try:
        payments = await adb.get_user_payments(user.id, limit=10)
        if not payments:
            await query.edit_message_text(
                "<b>[ VIP BILLING HISTORY ]</b>\n"
                "Belum ada riwayat pembayaran.\n"
                "Beli paket VIP untuk mulai.",
                parse_mode="HTML",
                reply_markup=back_markup
            )
            return

        header_text = "<b>[ VIP BILLING HISTORY ]</b>\n"
        lines = []
        for p in payments:
            status_lbl = _STATUS_EMOJI.get(p["status"], "?")
            created = datetime.fromisoformat(p["created_at"]).strftime("%d/%m/%Y %H:%M")
            lines.append(
                f"<b>{status_lbl}</b> {p['package_days']} Hari — <code>{_fmt_price(p['amount'])}</code>\n"
                f"<blockquote>• Tanggal: <code>{created}</code>\n"
                f"• Order ID: <code>{p['order_id']}</code></blockquote>"
            )

        history_content = "\n".join(lines)
        text = f"{header_text}{history_content}"
        await query.edit_message_text(
            text=text[:4000],
            parse_mode="HTML",
            reply_markup=back_markup
        )

    except Exception as exc:
        logger.error("[VIP] vip_history error: %s", exc, exc_info=True)
        try:
            await query.edit_message_text(
                "Gagal memuat riwayat. Coba lagi.",
                reply_markup=back_markup
            )
        except Exception:
            await context.bot.send_message(
                chat_id=chat_id,
                text="Gagal memuat riwayat. Coba lagi.",
                reply_markup=back_markup
            )


# ──────────────────────────────────────────────────────────────────────────────
# Helper: hapus pesan QR lama setelah pembayaran selesai
# ──────────────────────────────────────────────────────────────────────────────

async def _delete_qr_message(bot, payment: dict):
    """
    Hapus pesan QR lama dari chat user.
    Dipanggil setelah pembayaran selesai, dibatalkan, atau dikonfirmasi.
    """
    chat_id    = payment.get("qr_chat_id")
    message_id = payment.get("qr_message_id")
    if not chat_id or not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception as exc:
        logger.debug("[VIP] Gagal hapus QR message: %s", exc)
