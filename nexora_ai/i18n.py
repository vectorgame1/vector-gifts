LANGUAGES = {
    "ru": "🇷🇺 Русский",
    "be": "🇧🇾 Беларуская",
    "en": "🇬🇧 English",
    "pl": "🇵🇱 Polski",
}

TEXTS = {
    "ru": {
        "welcome": "<b>NEXORA AI</b> · твой AI-помощник, {name}!\n\nОтвечай на вопросы, разбирай сложные темы, создавай тексты и работай с идеями.\n\nВыбери нужный раздел в меню ниже. Презентации PowerPoint доступны в PRO.",
        "chat": "AI Чат", "images": "AI Изображения",
        "writer": "AI Писатель", "profile": "Профиль",
        "language": "Язык", "rules": "Правила", "support": "Поддержка", "choose_language": "Выбери язык:",
        "language_saved": "✅ Язык сохранён. Добро пожаловать в NEXORA AI!",
        "chat_info": "Режим AI-чата выбран. Напиши вопрос или опиши задачу.",
        "images_info": "Чтобы создать изображение, отправь команду /image и добавь описание.",
        "writer_info": "Режим AI Writer выбран. Напиши, какой текст создать, улучшить или перевести.",
        "profile_info": "👤 Твой профиль\nID: {user_id}",
        "ai_not_connected": "Сейчас не удалось получить ответ от AI-провайдера. Попробуй ещё раз немного позже.",
        "admin_stats": "🛠 Панель администратора\nПользователей: {users}",
        "unknown": "Неизвестная команда.",
    },
    "be": {
        "welcome": "<b>NEXORA AI</b> · твой AI-памочнік, {name}!\n\nАтрымлівай адказы, разбірай складаныя тэмы, стварай тэксты і працуй з ідэямі.\n\nВыберы патрэбны раздзел у меню ніжэй. Прэзентацыі PowerPoint даступныя ў PRO.",
        "chat": "AI Чат", "images": "AI Выявы",
        "writer": "AI Аўтар", "profile": "Профіль",
        "language": "Мова", "rules": "Правілы", "support": "Падтрымка", "choose_language": "Выберы мову:",
        "language_saved": "✅ Мова захавана. Вітаем у NEXORA AI!",
        "chat_info": "Рэжым AI-чата ўключаны. Напішы пытанне або апішы задачу.",
        "images_info": "Каб стварыць выяву, адпраў каманду /image і дадай апісанне.",
        "writer_info": "Рэжым AI Writer уключаны. Напішы, які тэкст стварыць, палепшыць або перакласці.",
        "profile_info": "👤 Твой профіль\nID: {user_id}",
        "ai_not_connected": "Зараз не атрымалася атрымаць адказ ад AI-правайдара. Паспрабуй пазней.",
        "admin_stats": "🛠 Панэль адміністратара\nКарыстальнікаў: {users}",
        "unknown": "Невядомая каманда.",
    },
    "en": {
        "welcome": "<b>NEXORA AI</b> · your AI assistant, {name}!\n\nGet answers, explore difficult topics, write and improve text, and develop ideas.\n\nChoose a section from the menu below. PowerPoint presentations are available with PRO.",
        "chat": "AI Chat", "images": "AI Images",
        "writer": "AI Writer", "profile": "Profile",
        "language": "Language", "rules": "Rules", "support": "Support", "choose_language": "Choose your language:",
        "language_saved": "✅ Language saved. Welcome to NEXORA AI!",
        "chat_info": "AI Chat is ready. Send a question or describe what you need.",
        "images_info": "To generate an image, send /image followed by your description.",
        "writer_info": "AI Writer is ready. Tell me what you want to create, improve, or translate.",
        "profile_info": "👤 Your profile\nID: {user_id}",
        "ai_not_connected": "The AI provider could not return a response just now. Please try again shortly.",
        "admin_stats": "🛠 Admin panel\nUsers: {users}",
        "unknown": "Unknown command.",
    },
    "pl": {
        "welcome": "<b>NEXORA AI</b> · Twój asystent AI, {name}!\n\nUzyskuj odpowiedzi, poznawaj trudne zagadnienia, twórz teksty i rozwijaj pomysły.\n\nWybierz sekcję z menu poniżej. Prezentacje PowerPoint są dostępne w PRO.",
        "chat": "Czat AI", "images": "Obrazy AI",
        "writer": "AI Writer", "profile": "Profil",
        "language": "Język", "rules": "Zasady", "support": "Pomoc", "choose_language": "Wybierz język:",
        "language_saved": "✅ Język zapisany. Witamy w NEXORA AI!",
        "chat_info": "Czat AI jest gotowy. Wyślij pytanie lub opisz zadanie.",
        "images_info": "Aby wygenerować obraz, wyślij /image i dodaj opis.",
        "writer_info": "AI Writer jest gotowy. Napisz, jaki tekst utworzyć, poprawić lub przetłumaczyć.",
        "profile_info": "👤 Twój profil\nID: {user_id}",
        "ai_not_connected": "Dostawca AI nie zwrócił teraz odpowiedzi. Spróbuj ponownie za chwilę.",
        "admin_stats": "🛠 Panel administratora\nUżytkownicy: {users}",
        "unknown": "Nieznana komenda.",
    },
}

def detect_language(language_code: str | None) -> str:
    code = (language_code or "").lower().split("-", 1)[0]
    return code if code in TEXTS else "ru"
