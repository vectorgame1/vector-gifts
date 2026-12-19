LANGUAGES = {
    "ru": "🇷🇺 Русский",
    "be": "🇧🇾 Беларуская",
    "en": "🇬🇧 English",
    "pl": "🇵🇱 Polski",
}

TEXTS = {
    "ru": {
        "welcome": "✨ <b>NEXORA AI</b> · твой AI-помощник, {name}!\n\n💬 Общайся с ИИ\n🎨 Создавай изображения по описанию\n✍️ Пиши и улучшай тексты\n📊 Готовь презентации\n\n👇 Выбери нужный раздел в меню:",
        "chat": "AI Чат", "images": "AI Изображения",
        "writer": "AI Писатель", "profile": "Профиль",
        "language": "Язык", "rules": "Правила", "support": "Поддержка", "choose_language": "Выбери язык:",
        "language_saved": "✅ Язык сохранён. Добро пожаловать в NEXORA AI!",
        "chat_info": "💬 Режим AI-чата выбран. Подключение ИИ-провайдера будет следующим этапом.",
        "images_info": "🖼 Генерация изображений появится после подключения сервиса изображений.",
        "writer_info": "✍️ Помощник для текстов будет доступен после подключения ИИ.",
        "profile_info": "👤 Твой профиль\nID: {user_id}",
        "ai_not_connected": "🐻 Я получил твоё сообщение! ИИ-модель пока не подключена. Мы добавим её после выбора поддерживаемого провайдера.",
        "admin_stats": "🛠 Панель администратора\nПользователей: {users}",
        "unknown": "Неизвестная команда.",
    },
    "be": {
        "welcome": "🐻 Вітаем у NEXORA AI, {name}!\n\nТвой ІІ-памочнік новага пакалення. Выберы, што хочаш зрабіць:",
        "chat": "AI Чат", "images": "AI Выявы",
        "writer": "AI Аўтар", "profile": "Профіль",
        "language": "Мова", "rules": "Правілы", "support": "Падтрымка", "choose_language": "Выберы мову:",
        "language_saved": "✅ Мова захавана. Вітаем у NEXORA AI!",
        "chat_info": "💬 Рэжым AI-чата выбраны. Падключэнне ІІ-правайдара будзе наступным этапам.",
        "images_info": "🖼 Генерацыя выяў з'явіцца пасля падключэння сэрвісу.",
        "writer_info": "✍️ Памочнік для тэкстаў будзе даступны пасля падключэння ІІ.",
        "profile_info": "👤 Твой профіль\nID: {user_id}",
        "ai_not_connected": "🐻 Я атрымаў тваё паведамленне! ІІ-мадэль пакуль не падключана.",
        "admin_stats": "🛠 Панэль адміністратара\nКарыстальнікаў: {users}",
        "unknown": "Невядомая каманда.",
    },
    "en": {
        "welcome": "🐻 Welcome to NEXORA AI, {name}!\n\nYour next-generation AI assistant. Choose what you'd like to do:",
        "chat": "AI Chat", "images": "AI Images",
        "writer": "AI Writer", "profile": "Profile",
        "language": "Language", "rules": "Rules", "support": "Support", "choose_language": "Choose your language:",
        "language_saved": "✅ Language saved. Welcome to NEXORA AI!",
        "chat_info": "💬 AI Chat selected. Connecting an AI provider is the next step.",
        "images_info": "🖼 Image generation will be available after an image provider is connected.",
        "writer_info": "✍️ Writing tools will be available after an AI provider is connected.",
        "profile_info": "👤 Your profile\nID: {user_id}",
        "ai_not_connected": "🐻 I received your message! The AI model isn't connected yet. We'll add it after selecting a supported provider.",
        "admin_stats": "🛠 Admin panel\nUsers: {users}",
        "unknown": "Unknown command.",
    },
    "pl": {
        "welcome": "🐻 Witamy w NEXORA AI, {name}!\n\nTwój asystent AI nowej generacji. Wybierz, co chcesz zrobić:",
        "chat": "Czat AI", "images": "Obrazy AI",
        "writer": "AI Writer", "profile": "Profil",
        "language": "Język", "rules": "Zasady", "support": "Pomoc", "choose_language": "Wybierz język:",
        "language_saved": "✅ Język zapisany. Witamy w NEXORA AI!",
        "chat_info": "💬 Wybrano czat AI. Podłączenie dostawcy AI będzie następnym etapem.",
        "images_info": "🖼 Generowanie obrazów pojawi się po podłączeniu usługi.",
        "writer_info": "✍️ Asystent tekstowy będzie dostępny po podłączeniu AI.",
        "profile_info": "👤 Twój profil\nID: {user_id}",
        "ai_not_connected": "🐻 Otrzymałem wiadomość! Model AI nie jest jeszcze podłączony.",
        "admin_stats": "🛠 Panel administratora\nUżytkownicy: {users}",
        "unknown": "Nieznana komenda.",
    },
}

def detect_language(language_code: str | None) -> str:
    code = (language_code or "").lower().split("-", 1)[0]
    return code if code in TEXTS else "ru"
