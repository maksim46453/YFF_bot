
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters, CallbackQueryHandler
from openai import OpenAI
from settings import TOKEN
import sqlite3 
import os
import asyncio


async def start_ai_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.message.reply_text("Вас вітає ШІ, чим можу допомогти?")
    context.user_data['ai_mode'] = True

DB_PATH = os.path.join(os.path.dirname(__file__), "database.db")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER,
            username TEXT,
            phone TEXT,
            level TEXT
        )
    """)
    # Create tasks table if not exists
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER,
            task TEXT,
            completed INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    # Ensure columns exist (for older DBs)
    cursor.execute("PRAGMA table_info(users)")
    cols = [r[1] for r in cursor.fetchall()]
    if 'level' not in cols:
        cursor.execute("ALTER TABLE users ADD COLUMN level TEXT")
    cursor.execute("PRAGMA table_info(tasks)")
    cols = [r[1] for r in cursor.fetchall()]
    if 'completed' not in cols:
        try:
            cursor.execute("ALTER TABLE tasks ADD COLUMN completed INTEGER DEFAULT 0")
        except Exception:
            pass
    conn.commit()
    conn.close()





client = OpenAI(
    base_url = "https://openrouter.ai/api/v1",
    api_key = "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"
)

keyboard = [
    [
        InlineKeyboardButton("Запустити ШІ", callback_data='start_ai'),
        InlineKeyboardButton("Створити завдання", callback_data='create_task')
    ]
]
def build_level_keyboard():
    # Five levels: Новачок, Початковий, Середній, Просунутий, Експерт
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Новачок", callback_data='set_level_Новачок')],
        [InlineKeyboardButton("Початковий", callback_data='set_level_Початковий')],
        [InlineKeyboardButton("Середній", callback_data='set_level_Середній')],
        [InlineKeyboardButton("Просунутий", callback_data='set_level_Просунутий')],
        [InlineKeyboardButton("Експерт", callback_data='set_level_Експерт')]
    ])
async def create_task_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    telegram_id = query.from_user.id
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT task FROM tasks WHERE telegram_id=? ORDER BY id DESC LIMIT 1", (telegram_id,))
    row = cursor.fetchone()
    # Отримуємо рівень користувача, щоб підлаштувати складність
    cursor.execute("SELECT level FROM users WHERE telegram_id=?", (telegram_id,))
    lvl_row = cursor.fetchone()
    user_level = lvl_row[0] if lvl_row and lvl_row[0] else None

    # Відповідність рівню — короткий опис складності
    level_map = {
        'Новачок': 'дуже просте, підходить для абсолютних новачків',
        'Початковий': 'просте, підходить для тих, хто знайомий з основами',
        'Середній': 'середньої складності, передбачає знання основ та деякий досвід',
        'Просунутий': 'складне, вимагає глибших знань і практики',
        'Експерт': 'дуже складне, на рівні експерта'
    }
    level_desc = level_map.get(user_level, 'середньої складності')

    if row:
        last_task = row[0]
        prompt = (
            f"Останнє завдання для цього користувача було: '{last_task}'. "
            f"Створи нове завдання з мови програмування Python, яке буде складніше за попереднє, "
            f"але відповідатиме рівню користувача: {level_desc}. Дай лише текст завдання."
        )
    else:
        prompt = (
            f"Створи перше завдання з мови програмування Python для користувача. "
            f"Рівень користувача: {user_level if user_level else 'не вказано (вважати середній)'}. "
            f"Завдання повинно бути {level_desc}. Дай лише текст завдання."
        )
    try:
        # Повідомляємо користувачу, що треба зачекати
        await query.message.reply_text("Будь ласка, зачекайте: ШІ генерує завдання...")

        max_retries = 3
        delay = 1
        completion = None
        last_exception = None
        for attempt in range(1, max_retries + 1):
            try:
                completion = client.chat.completions.create(
                    model="deepseek/deepseek-r1-0528:free",
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=2000
                )
                break
            except Exception as e:
                last_exception = e
                msg = str(e).lower()
                # detect rate-limit / 429
                if '429' in msg or 'rate' in msg and ('limit' in msg or 'limited' in msg) or 'rate-limited' in msg:
                    if attempt < max_retries:
                        await query.message.reply_text(f"Провайдер тимчасово обмежив запити (спроба {attempt}/{max_retries}). Повтор через {delay} сек...")
                        await asyncio.sleep(delay)
                        delay *= 2
                        continue
                    else:
                        await query.message.reply_text("Провайдер тимчасово обмежив запити. Спробуйте пізніше або додайте власний ключ: https://openrouter.ai/settings/integrations")
                        raise
                else:
                    # інша помилка — пробуємо більше не повторювати
                    raise

        task_text = ""
        if completion:
            task_text = completion.choices[0].message.content.strip() if completion.choices and completion.choices[0].message.content else ""

        # Якщо відповідь порожня, пробуємо ще раз з більшим лімітом токенів
        if not task_text:
            try:
                completion = client.chat.completions.create(
                    model="deepseek/deepseek-r1-0528:free",
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=3000
                )
                task_text = completion.choices[0].message.content.strip() if completion.choices and completion.choices[0].message.content else ""
            except Exception as e:
                last_exception = e
                # якщо це rate-limit — поінформуємо
                msg = str(e).lower()
                if '429' in msg or 'rate' in msg and ('limit' in msg or 'limited' in msg):
                    await query.message.reply_text("Провайдер тимчасово обмежив запити при повторній спробі. Спробуйте пізніше або додайте власний ключ: https://openrouter.ai/settings/integrations")
                task_text = ""

        if task_text:
            # Зберігаємо нове завдання
            cursor.execute("INSERT INTO tasks (telegram_id, task, completed) VALUES (?, ?, 0)", (telegram_id, task_text))
            conn.commit()
            await query.message.reply_text(task_text)
        else:
            await query.message.reply_text("Помилка при створенні завдання: ШІ повернув порожній текст. Спробуйте пізніше.")
    except Exception as e:
        # Покращене повідомлення для rate-limit
        msg = str(e)
        if '429' in msg or 'rate' in msg.lower() and ('limit' in msg.lower() or 'limited' in msg.lower()):
            await query.message.reply_text("Провайдер тимчасово обмежив запити. Спробуйте пізніше або додайте власний ключ: https://openrouter.ai/settings/integrations")
        else:
            await query.message.reply_text(f"Помилка при створенні завдання: {str(e)}")
    finally:
        conn.close()


async def set_level_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data  # e.g., 'set_level_Новачок'
    if not data.startswith('set_level_'):
        return
    level = data.replace('set_level_', '')
    telegram_id = query.from_user.id
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM users WHERE telegram_id=?", (telegram_id,))
    row = cursor.fetchone()
    if row:
        cursor.execute("UPDATE users SET level=? WHERE telegram_id=?", (level, telegram_id))
    else:
        cursor.execute("INSERT INTO users (telegram_id, username, phone, level) VALUES (?, ?, ?, ?)", (telegram_id, query.from_user.username, None, level))
    conn.commit()
    conn.close()
    # Після збереження відразу показуємо меню користувача
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE telegram_id=?", (telegram_id,))
    total = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE telegram_id=? AND completed=1", (telegram_id,))
    completed = cursor.fetchone()[0]
    conn.close()

    text = f"Рівень збережено: {level}\nВаші дані:\n- Загальних завдань: {total}\n- Виконаних: {completed}\n- Рівень знань: {level}"
    menu_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("Створити завдання", callback_data='create_task')],
        [InlineKeyboardButton("Запустити ШІ", callback_data='start_ai')],
        [InlineKeyboardButton("Редагувати рівень", callback_data='edit_level')]
    ])
    await query.message.reply_text(text, reply_markup=menu_kb)


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    telegram_id = user.id
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE telegram_id=?", (telegram_id,))
    total = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE telegram_id=? AND completed=1", (telegram_id,))
    completed = cursor.fetchone()[0]
    cursor.execute("SELECT level FROM users WHERE telegram_id=?", (telegram_id,))
    row = cursor.fetchone()
    level = row[0] if row and row[0] else 'Невідомо'
    conn.close()

    kb = InlineKeyboardMarkup([[InlineKeyboardButton("Редагувати рівень", callback_data='edit_level')]])
    text = f"Ваші дані:\n- Загальних завдань: {total}\n- Виконаних: {completed}\n- Рівень знань: {level}"
    await update.message.reply_text(text, reply_markup=kb)


async def edit_level_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    # Show level keyboard again
    await query.message.reply_text("Оберіть новий рівень:", reply_markup=build_level_keyboard())



async def start(update: Update, context:ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    telegram_id = user.id
    username = user.username
    phone = None
 
    if update.message.contact:
        phone = update.message.contact.phone_number
    # Ensure user exists (insert only if not exists)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT level FROM users WHERE telegram_id=?", (telegram_id,))
    row = cursor.fetchone()
    if not row:
        cursor.execute("INSERT INTO users (telegram_id, username, phone, level) VALUES (?, ?, ?, ?)", (telegram_id, username, phone, None))
        conn.commit()
        # Prompt for level since it's a new user
        await update.message.reply_text("Вітаю! Будь ласка, оберіть ваш рівень знань з Python:", reply_markup=build_level_keyboard())
        conn.close()
        return

    # If user exists but level not set -> ask for level
    level = row[0]
    if not level:
        await update.message.reply_text("Будь ласка, оберіть ваш рівень знань з Python:", reply_markup=build_level_keyboard())
        conn.close()
        return

    # Якщо рівень встановлено — показуємо меню з статистикою
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE telegram_id=?", (telegram_id,))
    total = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE telegram_id=? AND completed=1", (telegram_id,))
    completed = cursor.fetchone()[0]
    conn.close()

    text = f"Оберіть опцію:\n- Загальних завдань: {total}\n- Виконаних: {completed}\n- Рівень знань: {level}"
    menu_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("Створити завдання", callback_data='create_task')],
        [InlineKeyboardButton("Запустити ШІ", callback_data='start_ai')],
        [InlineKeyboardButton("Редагувати рівень", callback_data='edit_level')]
    ])
    await update.message.reply_text(text, reply_markup=menu_kb)

 
# test

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_message = update.message.text
    if context.user_data.get('ai_mode'):
        await update.message.reply_text("Thinking...")
        try:
            completion = client.chat.completions.create(
                model="deepseek/deepseek-r1-0528:free",
                messages=[
                    {"role": "user", "content": user_message}
                ],
                max_tokens=5000
            )
            response = completion.choices[0].message.content
            await update.message.reply_text(response)
        except Exception as e:
            await update.message.reply_text(f"Помилка {str(e)}")
    else:
        await update.message.reply_text("Щоб звернутися до ШІ, натисніть кнопку 'Запустити ШІ'.")

def main():
    init_db()
    application = Application.builder().token(TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("menu", menu_command))
    # callbacks for setting level
    application.add_handler(CallbackQueryHandler(set_level_callback, pattern="^set_level_"))
    application.add_handler(CallbackQueryHandler(start_ai_callback, pattern="^start_ai$"))
    application.add_handler(CallbackQueryHandler(create_task_callback, pattern="^create_task$"))
    application.add_handler(CallbackQueryHandler(edit_level_callback, pattern="^edit_level$"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)) 

    application.run_polling()



if __name__ == "__main__":
    print("Bot started!")
    print("If you want to disable bot, use Ctrl + C")

    main()

