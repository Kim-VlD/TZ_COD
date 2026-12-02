#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Простой консольный эмулятор аэрогриля «АэроКонтроль-АГ».
Пошаговый диалог: на каждом шаге предлагаются варианты выбора.
Только стандартная библиотека Python 3.
"""
import queue
import sys
import threading
import time
from enum import Enum

# ---------------------------------------------------------------------------
# Константы
# ---------------------------------------------------------------------------
TIME_SCALE = 5.0          # ускорение виртуального времени (для демо)
LIGHT_TIMEOUT = 10        # секунд подсветки после любого события
TEMP_MIN = 80
TEMP_MAX = 200
TEMP_STEP = 10
# Гистерезис термостата: ТЭН включается ниже (target - HYST), выключается выше target
HYST = 3.0
# Скорость нагрева/остывания (°C в секунду виртуального времени)
HEAT_RATE_UP = 4.0        # ТЭН греет
COOL_RATE_DOWN = 0.8      # камера остывает без ТЭНа
FLIP_REMINDER = True      # напоминать о перевороте в середине готовки

# Предустановленные программы (температура, время, комментарий)
PRESETS = {
    "FRIES":   (200, 900,  "Картофель фри"),
    "CHICKEN": (180, 1200, "Курица"),
    "FISH":    (170, 720,  "Рыба"),
    "VEGGIE":  (160, 600,  "Овощи"),
    "REHEAT":  (150, 300,  "Разогрев"),
}

# ---------------------------------------------------------------------------
# Состояния
# ---------------------------------------------------------------------------
class State(Enum):
    IDLE     = "Ожидание"
    SETUP    = "Настройка"
    PREHEAT  = "Преднагрев"
    COOKING  = "Приготовление"
    PAUSE    = "Пауза"
    FINISH   = "Завершено"

# ---------------------------------------------------------------------------
# Фоновое чтение stdin
# ---------------------------------------------------------------------------
_input_queue: "queue.Queue[str]" = queue.Queue()

def _input_reader():
    while True:
        try:
            line = input()
        except EOFError:
            _input_queue.put("")
            return
        _input_queue.put(line)

def start_input_reader():
    t = threading.Thread(target=_input_reader, daemon=True)
    t.start()

def read_input(prompt=""):
    if prompt:
        print(prompt, end="", flush=True)
    return _input_queue.get()

# ---------------------------------------------------------------------------
# Эмулятор
# ---------------------------------------------------------------------------
class Airfryer:
    """Эмулятор аэрогриля."""
    def __init__(self):
        self.state = State.IDLE

        # Параметры программы
        self.target_temp = 180.0
        self.target_time = 0.0

        # Текущее состояние «железа»
        self.current_temp = 25.0      # температура камеры
        self.remaining_time = 0.0
        self.basket_open = False      # корзина открыта
        self.heater_on = False        # ТЭН
        self.fan_on = False           # вентилятор
        self.light_on = True          # подсветка камеры
        self.light_timer = LIGHT_TIMEOUT
        self.flip_done = False        # напоминание о перевороте отправлено
        self.virtual_time = 0.0

    # --- форматирование -------------------------------------------------
    def fmt_time(self, seconds):
        seconds = int(max(0, seconds))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def fmt_temp(self, t):
        return f"{int(round(t)):3d}°C"

    def apply_event_light(self):
        self.light_on = True
        self.light_timer = LIGHT_TIMEOUT

    def show_status(self):
        bsk = "ОТКР" if self.basket_open else "ЗАКР"
        hea = "ВКЛ " if self.heater_on else "ВЫКЛ"
        fan = "ВКЛ " if self.fan_on else "ВЫКЛ"

        if self.state in (State.IDLE, State.SETUP):
            display_time = self.target_time
        elif self.state == State.FINISH:
            display_time = 0
        else:
            display_time = self.remaining_time

        print("\n" + "-" * 50)
        print(f"  Состояние  : {self.state.value}")
        print(f"  Дисплей    : {self.fmt_time(display_time)}  |  T: {self.fmt_temp(self.current_temp)}")
        print(f"  Корзина: {bsk}   ТЭН: {hea}   Вентилятор: {fan}   Свет: {'ВКЛ' if self.light_on else 'ВЫКЛ'}")
        print(f"  Цель       : {self.fmt_temp(self.target_temp)}  {self.fmt_time(self.target_time)}")
        print("-" * 50)

    # --- основной тик ---------------------------------------------------
    def tick(self, real_dt):
        dt = real_dt * TIME_SCALE
        self.virtual_time += dt

        # Таймер подсветки
        if self.light_timer > 0:
            self.light_timer -= dt
            if self.light_timer <= 0:
                self.light_on = False
                self.light_timer = 0

        # ---------- PREHEAT ----------
        if self.state == State.PREHEAT:
            self.fan_on = True
            if self.current_temp < self.target_temp:
                self.heater_on = True
                self.current_temp += HEAT_RATE_UP * dt
                if self.current_temp > self.target_temp:
                    self.current_temp = self.target_temp
            else:
                # достигли цели — выключаем ТЭН, но вентилятор ещё крутится
                self.heater_on = False
                if self.current_temp >= self.target_temp:
                    # преднагрев завершён → старт готовки
                    self.state = State.COOKING
                    self.remaining_time = float(self.target_time)
                    self.flip_done = False
                    print("\n[OK] Преднагрев завершён. Начинаем готовить.")
                    self.apply_event_light()
            return

        # ---------- COOKING ----------
        if self.state == State.COOKING:
            # Открытие корзины → пауза
            if self.basket_open:
                self.state = State.PAUSE
                self.heater_on = False
                self.fan_on = False
                self.apply_event_light()
                return

            self.fan_on = True

            # Термостат с гистерезисом
            if self.heater_on:
                if self.current_temp >= self.target_temp:
                    self.heater_on = False
            else:
                if self.current_temp <= self.target_temp - HYST:
                    self.heater_on = True

            # Изменение температуры
            if self.heater_on:
                self.current_temp += HEAT_RATE_UP * dt
                if self.current_temp > self.target_temp + 1.0:
                    self.current_temp = self.target_temp + 1.0
            else:
                self.current_temp -= COOL_RATE_DOWN * dt
                if self.current_temp < self.target_temp - HYST - 1.0:
                    self.current_temp = self.target_temp - HYST - 1.0

            # Учёт времени
            self.remaining_time -= dt

            # Напоминание о перевороте в середине
            if (FLIP_REMINDER and not self.flip_done
                    and self.target_time > 0
                    and self.remaining_time <= self.target_time / 2):
                self.flip_done = True
                print("\n[!] СЕРЕДИНА ГОТОВКИ: рекомендуется перевернуть блюдо (FLIP).")
                self.apply_event_light()

            if self.remaining_time <= 0:
                self.remaining_time = 0
                self.heater_on = False
                self.fan_on = False
                self.state = State.FINISH
                self.apply_event_light()
                print("\n>>> ВРЕМЯ ВЫШЛО. ПРИГОТОВЛЕНИЕ ЗАВЕРШЕНО.")

    # --- действия -------------------------------------------------------
    def start_preheat(self):
        if self.basket_open:
            print("\n[!] Корзина открыта — запуск невозможен.")
            return False
        if self.target_time <= 0:
            print("\n[!] Время не задано.")
            return False
        self.heater_on = True
        self.fan_on = True
        self.state = State.PREHEAT
        self.apply_event_light()
        print(f"\n[OK] Преднагрев до {self.fmt_temp(self.target_temp)}...")
        return True

    def pause_cooking(self):
        if self.state in (State.COOKING, State.PREHEAT):
            self.state = State.PAUSE
            self.heater_on = False
            self.fan_on = False
            self.apply_event_light()
            print("\n[OK] Пауза.")

    def resume_cooking(self):
        if self.state == State.PAUSE and not self.basket_open:
            # Если преднагрев ещё не был завершён — возвращаемся в PREHEAT
            if self.current_temp < self.target_temp:
                self.state = State.PREHEAT
            else:
                self.state = State.COOKING
            self.heater_on = True
            self.fan_on = True
            self.apply_event_light()
            print("\n[OK] Продолжение.")
        elif self.basket_open:
            print("\n[!] Корзина открыта — сначала закройте.")

    def open_basket(self):
        if self.basket_open:
            print("\n[!] Корзина уже открыта.")
            return
        self.basket_open = True
        self.apply_event_light()
        if self.state in (State.COOKING, State.PREHEAT):
            self.pause_cooking()
            print("  Корзина открыта во время работы — пауза.")
        else:
            print("\nКорзина открыта.")

    def close_basket(self):
        if not self.basket_open:
            print("\n[!] Корзина уже закрыта.")
            return
        self.basket_open = False
        self.apply_event_light()
        print("\nКорзина закрыта.")

    def toggle_basket(self):
        if self.basket_open:
            self.close_basket()
        else:
            self.open_basket()

    def reset(self):
        self.state = State.IDLE
        self.target_time = 0.0
        self.remaining_time = 0.0
        self.heater_on = False
        self.fan_on = False
        self.flip_done = False
        self.apply_event_light()

# ---------------------------------------------------------------------------
# Вспомогательные функции диалога
# ---------------------------------------------------------------------------
def ask_choice(prompt, options):
    print(f"\n{prompt}")
    for i, (_, label) in enumerate(options, 1):
        print(f"  {i}. {label}")
    while True:
        raw = read_input("Ваш выбор: ").strip()
        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(options):
                return options[idx][0]
        print("  [!] Неверный ввод, попробуйте снова.")

def ask_int(prompt, lo, hi):
    while True:
        raw = read_input(f"{prompt} ({lo}..{hi}): ").strip()
        if raw.lstrip("-").isdigit():
            val = int(raw)
            if lo <= val <= hi:
                return val
        print("  [!] Неверное число.")

def print_presets_table():
    print("\nПредустановленные программы:")
    print("  " + "-" * 46)
    print(f"  {'Код':<10}{'T, °C':<10}{'Время':<10}{'Описание'}")
    print("  " + "-" * 46)
    for code, (t, s, name) in PRESETS.items():
        m, sec = divmod(s, 60)
        print(f"  {code:<10}{t:<10}{m:02d}:{sec:02d}    {name}")
    print("  " + "-" * 46)

def dialog_temp(emu):
    print(f"\nДиапазон температур: {TEMP_MIN}..{TEMP_MAX} °C, шаг {TEMP_STEP} °C.")
    options = []
    for t in range(TEMP_MIN, TEMP_MAX + 1, TEMP_STEP):
        mark = "  ← текущая" if t == int(emu.target_temp) else ""
        options.append((t, f"{t} °C{mark}"))
    chosen = ask_choice("Выберите температуру:", options)
    emu.target_temp = float(chosen)
    emu.apply_event_light()
    print(f"\nТемпература установлена: {emu.fmt_temp(emu.target_temp)}")

def dialog_preset(emu):
    print_presets_table()
    options = []
    for code, (t, s, name) in PRESETS.items():
        m, sec = divmod(s, 60)
        options.append((code, f"{code} — {name} ({t}°C, {m:02d}:{sec:02d})"))
    chosen = ask_choice("Выберите программу:", options)
    t, s, name = PRESETS[chosen]
    emu.target_temp = float(t)
    emu.target_time = float(s)
    emu.apply_event_light()
    print(f"\nПрограмма '{name}': {emu.fmt_temp(emu.target_temp)} на {emu.fmt_time(emu.target_time)}.")

# ---------------------------------------------------------------------------
# Ожидание во время приготовления / преднагрева
# ---------------------------------------------------------------------------
def wait_cooking(emu):
    print("\nИдёт работа. Enter — меню (пауза/корзина/прервать).")
    last_time = time.time()
    last_print = 0.0
    while emu.state in (State.COOKING, State.PREHEAT):
        now = time.time()
        dt = now - last_time
        last_time = now
        emu.tick(dt)
        if now - last_print >= 0.1:
            last_print = now
            hea = "ВКЛ " if emu.heater_on else "ВЫКЛ"
            fan = "ВКЛ " if emu.fan_on else "ВЫКЛ"
            phase = "PREHEAT" if emu.state == State.PREHEAT else "COOK "
            print(
                f"\r  [{phase}] T={emu.fmt_temp(emu.current_temp)}  "
                f"Осталось: {emu.fmt_time(emu.remaining_time)}  "
                f"| ТЭН: {hea} | Вент: {fan}  ",
                end="", flush=True,
            )
        if _enter_pressed():
            print()
            return True
        time.sleep(0.05)
    print()
    return False

def _enter_pressed():
    try:
        _input_queue.get_nowait()
        return True
    except queue.Empty:
        return False

# ---------------------------------------------------------------------------
# Диалоги
# ---------------------------------------------------------------------------
def dialog_idle(emu):
    choice = ask_choice(
        "Что будем делать?",
        [
            ("setup",   "Настроить программу (температура, время)"),
            ("preset",  "Выбрать программу из списка"),
            ("basket",  "Открыть/закрыть корзину"),
            ("exit",    "Выход"),
        ],
    )
    if choice == "setup":
        emu.state = State.SETUP
    elif choice == "preset":
        dialog_preset(emu)
        if emu.start_preheat():
            if not wait_cooking(emu) and emu.state == State.FINISH:
                print("\n>>> ВРЕМЯ ВЫШЛО. ПРИГОТОВЛЕНИЕ ЗАВЕРШЕНО.")
    elif choice == "basket":
        emu.toggle_basket()
    elif choice == "exit":
        return False
    return True

def dialog_setup(emu):
    choice = ask_choice(
        "Настройка программы:",
        [
            ("temp",   f"Задать температуру (сейчас {emu.fmt_temp(emu.target_temp)})"),
            ("time",   f"Задать время (сейчас {emu.fmt_time(emu.target_time)})"),
            ("basket", "Открыть/закрыть корзину"),
            ("start",  "СТАРТ (с преднагревом)"),
            ("reset",  "Сброс в ожидание"),
        ],
    )
    if choice == "temp":
        dialog_temp(emu)
    elif choice == "time":
        emu.target_time = ask_int("Время в секундах", 1, 3600)
        emu.apply_event_light()
        print(f"\nВремя: {emu.fmt_time(emu.target_time)}")
    elif choice == "basket":
        emu.toggle_basket()
    elif choice == "start":
        if emu.start_preheat():
            if not wait_cooking(emu) and emu.state == State.FINISH:
                print("\n>>> ВРЕМЯ ВЫШЛО. ПРИГОТОВЛЕНИЕ ЗАВЕРШЕНО.")
    elif choice == "reset":
        emu.reset()

def dialog_cooking(emu):
    """Меню, открываемое по Enter во время работы."""
    choice = ask_choice(
        "Аэрогриль работает. Что делаем?",
        [
            ("pause",   "Пауза (сохранить время)"),
            ("basket",  "Открыть корзину (пауза)"),
            ("flip",    "Перевернуть блюдо (сбросить напоминание)"),
            ("abort",   "Прервать и сбросить в ожидание"),
            ("resume",  "Продолжить (вернуться к работе)"),
        ],
    )
    if choice == "pause":
        emu.pause_cooking()
    elif choice == "basket":
        emu.open_basket()
    elif choice == "flip":
        emu.flip_done = True
        emu.apply_event_light()
        print("\n[OK] Напоминание о перевороте учтено.")
    elif choice == "abort":
        emu.reset()
        print("\nПриготовление прервано пользователем.")
    elif choice == "resume":
        if not wait_cooking(emu) and emu.state == State.FINISH:
            print("\n>>> ВРЕМЯ ВЫШЛО. ПРИГОТОВЛЕНИЕ ЗАВЕРШЕНО.")

def dialog_pause(emu):
    """Меню состояния «Пауза»."""
    bsk_state = "открыта" if emu.basket_open else "закрыта"
    choice = ask_choice(
        "Пауза:",
        [
            ("resume", "Продолжить (только если корзина закрыта)"),
            ("basket", f"Открыть/закрыть корзину (сейчас {bsk_state})"),
            ("abort",  "Прервать и сбросить в ожидание"),
        ],
    )
    if choice == "resume":
        if emu.basket_open:
            print("\n[!] Корзина открыта — сначала закройте её.")
        else:
            emu.resume_cooking()
            if emu.state in (State.COOKING, State.PREHEAT):
                if not wait_cooking(emu) and emu.state == State.FINISH:
                    print("\n>>> ВРЕМЯ ВЫШЛО. ПРИГОТОВЛЕНИЕ ЗАВЕРШЕНО.")
    elif choice == "basket":
        emu.toggle_basket()
    elif choice == "abort":
        emu.reset()
        print("\nПриготовление прервано пользователем.")

def dialog_finish(emu):
    print("\n*** ПРИГОТОВЛЕНИЕ ЗАВЕРШЕНО ***")
    choice = ask_choice(
        "Готово!",
        [
            ("reset", "Сброс в ожидание"),
            ("exit",  "Выход"),
        ],
    )
    if choice == "reset":
        emu.reset()
    elif choice == "exit":
        return False
    return True

# ---------------------------------------------------------------------------
# Главный цикл
# ---------------------------------------------------------------------------
def main():
    emu = Airfryer()
    start_input_reader()
    last_time = time.time()
    print("=== АэроКонтроль-АГ ===")
    print("Пошаговый диалог: выбирайте пункты меню цифрами.")
    try:
        running = True
        while running:
            now = time.time()
            emu.tick(now - last_time)
            last_time = now
            emu.show_status()

            if emu.state == State.IDLE:
                running = dialog_idle(emu)
            elif emu.state == State.SETUP:
                dialog_setup(emu)
            elif emu.state in (State.COOKING, State.PREHEAT):
                dialog_cooking(emu)
            elif emu.state == State.PAUSE:
                dialog_pause(emu)
            elif emu.state == State.FINISH:
                running = dialog_finish(emu)

            time.sleep(0.02)
        print("\nВыход. До встречи!")
    except KeyboardInterrupt:
        print("\nПрервано пользователем. Выход.")
    except Exception as exc:
        print(f"\nКритическая ошибка: {exc}")
        sys.exit(1)

if __name__ == "__main__":
    main()