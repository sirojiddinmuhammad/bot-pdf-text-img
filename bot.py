"""
Telegram PDF Bot
Принимает PDF → делает скриншоты страниц + извлекает текст → отправляет красиво
"""

import os
import logging
import tempfile
import subprocess
import glob
from pathlib import Path

import pdfplumber
from pypdf import PdfReader
from telegram import Update, InputMediaPhoto
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

# ─── Настройки ───────────────────────────────────────────────────────────────
BOT_TOKEN = os.getenv("BOT_TOKEN", "СЮДА_ВСТАВЬ_ТОКЕН_БОТА")  # ← Railway'da env variable orqali
MAX_PAGES_PHOTO = 5      # максимум страниц-картинок (Telegram лимит 10 в альбоме)
MAX_PAGES_TEXT  = 3      # максимум страниц для извлечения текста
DPI             = 150    # качество скриншота страницы
# ─────────────────────────────────────────────────────────────────────────────

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ─── Вспомогательные функции ─────────────────────────────────────────────────

def pdf_to_images(pdf_path: str, out_dir: str, max_pages: int = MAX_PAGES_PHOTO) -> list[str]:
    """Конвертирует страницы PDF в JPEG через pdftoppm."""
    prefix = os.path.join(out_dir, "page")
    subprocess.run(
        [
            "pdftoppm", "-jpeg",
            "-r", str(DPI),
            "-f", "1",
            "-l", str(max_pages),
            pdf_path, prefix,
        ],
        check=True,
        capture_output=True,
    )
    images = sorted(glob.glob(os.path.join(out_dir, "page-*.jpg")))
    return images


def extract_text(pdf_path: str, max_pages: int = MAX_PAGES_TEXT) -> str:
    """Извлекает текст из PDF (первые N страниц)."""
    text_parts = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            total = len(pdf.pages)
            pages_to_read = min(total, max_pages)
            for i, page in enumerate(pdf.pages[:pages_to_read], 1):
                t = page.extract_text()
                if t and t.strip():
                    text_parts.append(f"📄 *Стр. {i}*\n{t.strip()}")
        return "\n\n".join(text_parts), total
    except Exception as e:
        logger.warning(f"pdfplumber error: {e}")
        # Fallback — pypdf
        try:
            reader = PdfReader(pdf_path)
            total = len(reader.pages)
            for i, page in enumerate(reader.pages[:max_pages], 1):
                t = page.extract_text()
                if t and t.strip():
                    text_parts.append(f"📄 *Стр. {i}*\n{t.strip()}")
            return "\n\n".join(text_parts), total
        except Exception as e2:
            logger.error(f"pypdf error: {e2}")
            return "", 0


def get_pdf_info(pdf_path: str) -> dict:
    """Получает мета-информацию о PDF."""
    info = {"title": "", "author": "", "pages": 0, "size_kb": 0}
    try:
        info["size_kb"] = os.path.getsize(pdf_path) // 1024
        reader = PdfReader(pdf_path)
        info["pages"] = len(reader.pages)
        meta = reader.metadata or {}
        info["title"]  = meta.get("/Title",  "").strip()
        info["author"] = meta.get("/Author", "").strip()
    except Exception:
        pass
    return info


def format_header(info: dict, filename: str) -> str:
    """Формирует красивый заголовок."""
    title  = info["title"]  or Path(filename).stem
    author = info["author"]
    pages  = info["pages"]
    size   = info["size_kb"]

    lines = [
        "╔══════════════════════════╗",
        "║   📑  PDF  ДОКУМЕНТ       ║",
        "╚══════════════════════════╝",
        "",
        f"📌 *{title}*",
    ]
    if author:
        lines.append(f"✍️ Автор: {author}")
    lines += [
        f"📖 Страниц: *{pages}*",
        f"💾 Размер: *{size} KB*",
        "",
        "─────────────────────────",
    ]
    return "\n".join(lines)


def chunk_text(text: str, limit: int = 3800) -> list[str]:
    """Разбивает длинный текст на части для Telegram (лимит 4096 символов)."""
    chunks = []
    while len(text) > limit:
        split_at = text.rfind("\n", 0, limit)
        if split_at == -1:
            split_at = limit
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip()
    if text:
        chunks.append(text)
    return chunks


# ─── Обработчики команд ──────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    msg = (
        "👋 *Привет!*\n\n"
        "Я конвертирую PDF в удобный формат:\n"
        "• 🖼 Скриншоты каждой страницы\n"
        "• 📝 Извлечённый текст\n\n"
        "Просто отправь мне PDF-файл!"
    )
    await update.message.reply_text(msg, parse_mode="Markdown")


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    msg = (
        "ℹ️ *Как пользоваться:*\n\n"
        "1. Отправь PDF-документ прямо в чат\n"
        "2. Я обработаю его и пришлю:\n"
        "   • Скриншоты страниц (до 5 шт.)\n"
        "   • Извлечённый текст (до 3 стр.)\n\n"
        f"⚙️ Настройки:\n"
        f"• Скриншотов: до {MAX_PAGES_PHOTO} стр.\n"
        f"• Текста: до {MAX_PAGES_TEXT} стр.\n"
        f"• DPI: {DPI}\n\n"
        "📌 Команды:\n"
        "/start — приветствие\n"
        "/help  — эта справка"
    )
    await update.message.reply_text(msg, parse_mode="Markdown")


async def handle_pdf(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    doc = update.message.document

    # Проверяем что это PDF
    if not (doc.mime_type == "application/pdf" or doc.file_name.lower().endswith(".pdf")):
        await update.message.reply_text(
            "⚠️ Пожалуйста, отправь именно PDF-файл.",
            parse_mode="Markdown",
        )
        return

    status_msg = await update.message.reply_text("⏳ Обрабатываю PDF...")

    with tempfile.TemporaryDirectory() as tmpdir:
        # 1. Скачиваем файл
        pdf_path = os.path.join(tmpdir, doc.file_name)
        file_obj = await ctx.bot.get_file(doc.file_id)
        await file_obj.download_to_drive(pdf_path)

        # 2. Информация о пересылке
        forward_info = ""
        if update.message.forward_origin:
            origin = update.message.forward_origin
            if hasattr(origin, "sender_user") and origin.sender_user:
                user = origin.sender_user
                name = f"{user.first_name} {user.last_name or ''}".strip()
                username = f" (@{user.username})" if user.username else ""
                forward_info += f"📨 *Переслано от:* {name}{username}\n"
            elif hasattr(origin, "chat") and origin.chat:
                forward_info += f"📨 *Переслано из:* {origin.chat.title}\n"
            elif hasattr(origin, "sender_user_name") and origin.sender_user_name:
                forward_info += f"📨 *Переслано от:* {origin.sender_user_name}\n"
            if hasattr(origin, "date") and origin.date:
                date_str = origin.date.strftime("%d.%m.%Y %H:%M")
                forward_info += f"📅 *Дата отправки:* {date_str}\n"

        # 3. Мета-информация
        info = get_pdf_info(pdf_path)
        header = format_header(info, doc.file_name)
        if forward_info:
            header = forward_info + "─────────────────────────\n" + header

        # 4. Конвертируем страницы в картинки
        images = []
        try:
            images = pdf_to_images(pdf_path, tmpdir, max_pages=MAX_PAGES_PHOTO)
        except Exception as e:
            logger.error(f"Image conversion failed: {e}")

        # 5. Извлекаем текст
        raw_text, total_pages = extract_text(pdf_path)

        # 6. Отправляем заголовок
        await status_msg.edit_text(header, parse_mode="Markdown")

        # 7. Отправляем альбом со скриншотами
        if images:
            media_group = [InputMediaPhoto(open(img, "rb")) for img in images]
            caption = (
                f"🖼 *Страницы документа* "
                f"(показано {len(images)} из {total_pages})"
                if total_pages > len(images)
                else f"🖼 *Все страницы документа* ({len(images)} шт.)"
            )
            media_group[0] = InputMediaPhoto(
                open(images[0], "rb"),
                caption=caption,
                parse_mode="Markdown",
            )
            await update.message.reply_media_group(media_group)
        else:
            await update.message.reply_text("⚠️ Не удалось создать скриншоты страниц.")

        # 8. Отправляем текст
        if raw_text.strip():
            pages_shown = min(total_pages, MAX_PAGES_TEXT)
            text_header = (
                f"📝 *Извлечённый текст*\n"
                f"_(страницы 1–{pages_shown} из {total_pages})_\n\n"
                "─────────────────────────\n\n"
            )
            full_text = text_header + raw_text

            for chunk in chunk_text(full_text):
                await update.message.reply_text(chunk, parse_mode="Markdown")

            if total_pages > MAX_PAGES_TEXT:
                await update.message.reply_text(
                    f"📌 _Показан текст первых {MAX_PAGES_TEXT} из {total_pages} страниц._",
                    parse_mode="Markdown",
                )
        else:
            await update.message.reply_text(
                "ℹ️ _Текст не найден. Возможно, PDF состоит из отсканированных изображений._",
                parse_mode="Markdown",
            )

        # Закрываем файлы
        for img in images:
            try:
                os.close(os.open(img, os.O_RDONLY))
            except Exception:
                pass


async def handle_other(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "📎 Отправь мне PDF-файл — и я его обработаю!\n"
        "Используй /help для справки.",
        parse_mode="Markdown",
    )


# ─── Запуск ──────────────────────────────────────────────────────────────────

def main() -> None:
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help",  cmd_help))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_pdf))
    app.add_handler(MessageHandler(filters.ALL, handle_other))

    logger.info("Бот запущен. Нажми Ctrl+C для остановки.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
