"""
core/qris.py - Generator QRIS Dinamis EMVCo (Static -> Dynamic + CRC16-CCITT)

Mengonversi string QRIS statis (misal DANA Bisnis / merchant QRIS) menjadi
QRIS dinamis dengan nominal terkunci (Tag 54) dan checksum CRC16 valid (Tag 63).
Semua gambar QR dirender di RAM (segno -> BytesIO) tanpa menulis file ke disk.
"""
import random
import string
from datetime import datetime
from typing import List, Tuple


def crc16_ccitt(payload: str) -> str:
    """Hitung CRC-16/CCITT-FALSE (init=0xFFFF, poly=0x1021) sesuai standar EMVCo QRIS."""
    crc = 0xFFFF
    for b in payload.encode("utf-8"):
        crc ^= (b << 8)
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def parse_tlv(payload: str) -> List[Tuple[str, str]]:
    """Parse top-level EMVCo TLV (Tag 2 digit, Length 2 digit, Value)."""
    tags: List[Tuple[str, str]] = []
    idx = 0
    total_len = len(payload)
    while idx < total_len:
        if idx + 4 > total_len:
            raise ValueError(f"TLV terpotong pada offset {idx}")
        tag = payload[idx:idx + 2]
        len_str = payload[idx + 2:idx + 4]
        if not tag.isdigit() or not len_str.isdigit():
            raise ValueError(f"Format TLV tidak valid pada offset {idx}: {payload[idx:idx+4]!r}")
        length = int(len_str)
        val_start = idx + 4
        val_end = val_start + length
        if val_end > total_len:
            raise ValueError(f"Panjang value TLV melebihi payload untuk tag {tag}")
        tags.append((tag, payload[val_start:val_end]))
        idx = val_end
    return tags


def validate_qris(qris: str) -> bool:
    """Validasi struktur TLV dan checksum CRC16 pada payload QRIS."""
    if not qris or len(qris) < 20:
        return False
    try:
        tags = parse_tlv(qris.strip())
    except ValueError:
        return False
    if not tags or tags[0][0] != "00" or tags[-1][0] != "63":
        return False
    if len(tags[-1][1]) != 4:
        return False
    expected_crc = crc16_ccitt(qris.strip()[:-4])
    return tags[-1][1].upper() == expected_crc


def extract_merchant_name(qris: str, default: str = "Merchant QRIS") -> str:
    """Ambil nama merchant (Tag 59) dari string QRIS."""
    try:
        for tag, value in parse_tlv(qris.strip()):
            if tag == "59" and value.strip():
                return value.strip()
    except ValueError:
        pass
    return default


def generate_dynamic_qris(static_qris: str, amount: int) -> str:
    """
    Konversi string QRIS statis menjadi QRIS dinamis dengan nominal `amount` (IDR).
    - Mengubah Tag 01 (Point of Initiation Method) menjadi '12' (Dynamic).
    - Menyisipkan Tag 54 (Transaction Amount) tepat setelah Tag 53 (Currency).
    - Menghitung ulang Tag 63 (CRC16-CCITT).
    """
    if not isinstance(amount, int) or amount <= 0:
        raise ValueError("Nominal QRIS harus bilangan bulat positif (IDR).")

    raw = static_qris.strip()
    if not validate_qris(raw):
        raise ValueError("String QRIS statis tidak valid atau checksum CRC16 salah.")

    tags = parse_tlv(raw)
    amount_str = str(amount)
    out_parts: List[str] = []
    amount_inserted = False

    for tag, value in tags:
        if tag == "63":
            # CRC lama dibuang, dihitung ulang di akhir
            continue
        if tag == "54":
            # Nominal lama (jika ada) diganti nominal baru
            continue
        if tag == "01":
            # 11 = static, 12 = dynamic
            value = "12"

        out_parts.append(f"{tag}{len(value):02d}{value}")

        if tag == "53":
            out_parts.append(f"54{len(amount_str):02d}{amount_str}")
            amount_inserted = True

    if not amount_inserted:
        # Fallback jika Tag 53 tidak ada (seharusnya selalu ada pada QRIS Indonesia)
        out_parts.append(f"54{len(amount_str):02d}{amount_str}")

    body_without_crc = "".join(out_parts) + "6304"
    checksum = crc16_ccitt(body_without_crc)
    result = body_without_crc + checksum

    if not validate_qris(result):
        raise ValueError("Gagal memvalidasi QRIS dinamis yang dihasilkan.")
    return result


def generate_order_id(user_id: int) -> str:
    """Buat Order ID unik untuk transaksi VIP."""
    date_str = datetime.now().strftime("%Y%m%d")
    suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"VIP{date_str}-{user_id}-{suffix}"
