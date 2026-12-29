# Готовый модуль для взрослого. Здесь нет ключа пользователя.
import re
import ssl
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from threading import Lock
import streamlit as st
from gigachat import GigaChat
from PIL import Image, ImageOps
import slova as s

MODEL = "GigaChat-2-Pro"
DAILY_LIMIT = 200
# Общий предел учитывает попытки связи в одном процессе за день по UTC.
# Перезапуск сбрасывает его. Расход токенов контролируйте и у поставщика.

def start():
    m = st.session_state
    if "chat" not in m:
        m.update(chat=[], picture=None, done=False, started=0, solved=0, hints=0, attempts=0)
    with st.expander("Моя тренировка", expanded=True):
        a, b = st.columns(2, wrap=False)
        a.metric("Задач начато", m.started)
        b.metric("Решено по версии ИИ", m.solved)
        a.metric("Подсказок", m.hints)
        b.metric("Попыток ответа", m.attempts)
        st.caption("«Новая задача» сохраняет счёт. Обновление вкладки начинает занятие заново.")
    if m.chat and st.button("🔄 " + s.NEXT):
        m.update(chat=[], picture=None, done=False)
        st.rerun()
    return m
# При первом запуске заводим тетрадь. При смене задачи очищаем только
# разговор и снимок, а отметку «решено» снимаем. Четыре числа сохраняются.

def task(number):
    st.caption("Задача и переписка уйдут в GigaChat. Убери имена, лица и личные данные.")
    modes = ["Напечатать задачу", "Загрузить готовое фото", "Сфотографировать"]
    mode = st.radio("Как дать задачу тренеру?", modes)
    field = mode + str(number)
    photo = None
    text = ""
    if mode == modes[0]:
        text = st.text_area("Условие задачи", key=field, max_chars=2500).strip()
    elif mode == modes[1]:
        photo = st.file_uploader("JPG или PNG до 8 МБ", ["jpg","jpeg","png"], key=field, max_upload_size=8)
    else:
        photo = st.camera_input("Покажи условие крупным планом", key=field)
    if not st.button(s.START, type="primary"):
        st.stop()
    if photo:
        text = "Помоги мне начать решать задачу на фото."
    if not text:
        stop("Сначала напиши условие или добавь фото.")
    return text, photo, False
# У новой задачи своё поле. Для снимка добавляем просьбу о помощи.
# В самом начале нужна подсказка, поэтому третье значение всегда False.

def read():
    m = st.session_state
    if not m.chat:
        return task(m.started)
    if m.picture:
        st.image(m.picture, caption="Твоя задача")
    for record in m.chat:
        st.chat_message(record["role"]).text(record["content"])
    if m.done:
        st.stop()
    with st.form("Ответ"):
        field = f"step-{m.started}-{len(m.chat)}"
        text = st.text_area("Мой шаг или итоговый ответ", key=field, max_chars=1200).strip()
        step = st.form_submit_button(s.STEP)
        final = st.form_submit_button(s.CHECK, type="primary")
    if not step and not final:
        st.stop()
    if not text:
        stop("Напиши свою мысль или ответ.")
    return text, None, final
# Если разговор начался, показываем его. После первого верного итога поле
# исчезает. Номер фото уже есть в первой записи, снова его не отправляем.

def hint(text, photo):
    if st.session_state.chat:
        text = "Мой шаг — " + text
    user, answer = ask(text, s.HINT_RULES, photo)
    if s.RIGHT in answer or re.search(r"ответ\s*[:=]|правильный ответ|будет равно|получится\s+\d", answer, re.I):
        answer = s.FIRST_HINT
    return user, answer
# Сторож ищет знакомые фразы. Он может пропустить ответ, записанный иначе.

def check(text):
    user, result = ask("Мой итоговый ответ — " + text, s.CHECK_RULES)
    return user, result.upper().strip(" .!\n")
# Убираем конечную точку и приводим слово к заглавным буквам.

def save(user, answer):
    st.session_state.chat.extend([user, {"role": "assistant", "content": answer}])
    st.rerun()
# extend добавляет обе записи в тетрадь. rerun обновляет страницу.

def stop(message):
    st.warning(message)
    st.stop()
# При ошибке показываем подсказку и останавливаем текущую попытку.

@st.cache_resource(max_entries=1)
def quota(day):
    return {"count": 0, "lock": Lock()}

def allow_call():
    counter = quota(datetime.now(timezone.utc).date())
    with counter["lock"]:
        if counter["count"] >= DAILY_LIMIT:
            stop("На сегодня запросы закончились. Попробуй позже.")
        counter["count"] += 1
# Каждый новый день у общего счётчика новое имя. Замок защищает от
# одновременного счёта двух запросов. Переписки и имена здесь не хранятся.

def connection():
    secure = ssl.create_default_context()
    cert = Path(__file__).with_name("root.cer")
    if cert.exists():
        data = cert.read_bytes()
        if b"BEGIN CERTIFICATE" in data:
            data = data.decode("utf-8-sig")
        secure.load_verify_locations(cadata=data)
    return secure
# Сначала проверяем сертификаты системы, затем добавляем официальный root.cer.

def clean_photo(photo):
    with Image.open(BytesIO(photo.getvalue()), formats=["JPEG", "PNG"]) as image:
        if image.width * image.height > 20000000:
            raise ValueError("Слишком много пикселей")
        image.thumbnail((2200, 2200))
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.info.clear()
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=92)
        return buffer.getvalue()
# Проверяем формат, уменьшаем снимок, удаляем исходное имя и EXIF.
# Надписи на самом снимке по-прежнему видны.

def ask(text, rules, photo=None):
    stage = "Ключ"
    try:
        key = st.secrets["GIGACHAT_KEY"].strip()
        if not key or not key.isascii():
            raise ValueError()
        stage = "Подготовка фото"
        picture = clean_photo(photo) if photo else None
        allow_call()
        stage = "Чтение сертификата"
        secure = connection()
        stage = "Вход в GigaChat"
        with st.spinner("Связываюсь с наставником…"), GigaChat(
            credentials=key, model=MODEL, ssl_context=secure, timeout=60
        ) as bot:
            bot.get_token()
            user = {"role": "user", "content": text}
            if picture:
                stage = "Загрузка фото"
                file = ("task.jpg", picture, "image/jpeg")
                user["attachments"] = [bot.upload_file(file).id_]
            stage = "Ответ наставника"
            system = {"role": "system", "content": rules}
            dialog = [system] + st.session_state.chat + [user]
            result = bot.chat({"messages": dialog, "max_tokens": 400})
            answer = result.choices[0].message.content.strip()
            if not answer:
                stop("Наставник не прислал ответ. Попробуй ещё раз.")
            if picture:
                st.session_state.picture = picture
            return user, answer
            # Передаём инструкцию, прошлый разговор и новую запись. В ответ
            # основной программе отдаём запись ученика и слова нейросети.
    except Exception as error:
        code = getattr(error, "status_code", type(error).__name__)
        st.error(f"{stage} — {code}")
        if stage == "Ключ" or code in (401, 403):
            stop("Попроси взрослого проверить GIGACHAT_KEY в Secrets и доступ к модели.")
        if stage == "Подготовка фото":
            stop("Выбери чёткое фото JPG или PNG до 20 мегапикселей. Можно обрезать поля.")
        if stage == "Чтение сертификата" or "CERTIFICATE_VERIFY_FAILED" in str(error):
            stop("Попроси взрослого проверить root.cer и время на сервере.")
        if code == 429:
            stop("Слишком много запросов. Попробуй позже.")
        stop("Попробуй ещё раз. Если ошибка повторится, сообщи взрослому этап и код.")
    # Секреты остаются на сервере. При ошибке ничего не записываем в тетрадь.
