LANGUAGES = {"ru": "🇷🇺 Русский", "en": "🇬🇧 English"}

TEXTS = {
 "ru": {
  "calculator":"🧮 Калькулятор","translator":"🌍 Переводчик","tools":"🧰 AI-инструменты","store":"⭐ Магазин Stars","slides":"📊 Презентации","premium":"💎 Тарифы","settings":"⚙️ Настройки",
  "welcome":"<b>NEXORA AI</b> · твой AI-помощник, {name}!\n\nОтвечай на вопросы, разбирай сложные темы, создавай тексты и работай с идеями.\n\nВыбери нужный раздел в меню ниже. Презентации PowerPoint доступны в PRO.",
  "chat":"💬 AI Чат","images":"🎨 AI Изображения","writer":"✍️ AI Писатель","profile":"👤 Профиль","language":"🌐 Язык","rules":"📜 Правила","support":"🛟 Поддержка",
  "choose_language":"Выбери язык:","language_saved":"✅ Язык сохранён. Добро пожаловать в NEXORA AI!",
  "chat_info":"Режим AI-чата выбран. Напиши вопрос или опиши задачу.","images_info":"Чтобы создать изображение, отправь команду /image и добавь описание.",
  "writer_info":"Режим AI Writer выбран. Напиши, какой текст создать, улучшить или перевести.","profile_info":"👤 Твой профиль",
  "ai_not_connected":"Сейчас не удалось получить ответ от AI-провайдера. Попробуй ещё раз немного позже.",
  "admin_stats":"🛠 Панель администратора\nПользователей: {users}","unknown":"Неизвестная команда."
 },
 "en": {
  "calculator":"🧮 Calculator","translator":"🌍 Translator","tools":"🧰 AI Tools","store":"⭐ Stars Store","slides":"📊 Presentations","premium":"💎 Plans","settings":"⚙️ Settings",
  "welcome":"<b>NEXORA AI</b> · your AI assistant, {name}!\n\nGet answers, explore difficult topics, write and improve text, and develop ideas.\n\nChoose a section from the menu below. PowerPoint presentations are available with PRO.",
  "chat":"💬 AI Chat","images":"🎨 AI Images","writer":"✍️ AI Writer","profile":"👤 Profile","language":"🌐 Language","rules":"📜 Rules","support":"🛟 Support",
  "choose_language":"Choose your language:","language_saved":"✅ Language saved. Welcome to NEXORA AI!",
  "chat_info":"AI Chat is ready. Send a question or describe what you need.","images_info":"To generate an image, send /image followed by your description.",
  "writer_info":"AI Writer is ready. Tell me what you want to create, improve, or translate.","profile_info":"👤 Your profile",
  "ai_not_connected":"The AI provider could not return a response just now. Please try again shortly.",
  "admin_stats":"🛠 Admin panel\nUsers: {users}","unknown":"Unknown command."
 }
}

def detect_language(language_code: str | None) -> str:
    code = (language_code or "").lower().split("-", 1)[0]
    return code if code in TEXTS else "ru"
