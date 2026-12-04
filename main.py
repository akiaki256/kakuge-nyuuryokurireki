import pygame
import json
import os
import sys
import threading
import queue
import time

# exe化時に作業ディレクトリをexeの場所に合わせる
if getattr(sys, 'frozen', False):
    os.chdir(os.path.dirname(sys.executable))
else:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

import inputs as inputs_lib
from config import (
    load_config, save_config, CONFIG_SECTIONS, MACRO_BUTTONS,
    get_input_display_name, get_input_for_key, set_input_for_key,
    clear_input_for_key,
)
from input_handler import InputHandler

SETTINGS_FILE = "settings.json"


# ========== 設定読み込み ==========

def load_settings():
    defaults = {
        "debounce_ms": 13,
        "unstable_ms": 29,
        "max_history": 19,
        "window_width": 280,
        "window_height": 720,
        "icon_size": 40,
        "background_color": [80, 80, 80],
        "line_separator_color": [100, 100, 100],
    }
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
            defaults.update(loaded)
    return defaults


# ========== 画像ロード ==========

def load_images(icon_size):
    images = {}

    direction_files = {
        "N": "N.png", "↑": "up.png", "↓": "down.png",
        "←": "left.png", "→": "right.png",
        "↖": "up_left.png", "↗": "up_right.png",
        "↙": "down_left.png", "↘": "down_right.png",
    }
    direction_red_files = {
        "↑": "up_red.png", "↓": "down_red.png",
        "←": "left_red.png", "→": "right_red.png",
        "↖": "up_left_red.png", "↗": "up_right_red.png",
        "↙": "down_left_red.png", "↘": "down_right_red.png",
    }
    button_files = {
        "LP": "LP.png", "MP": "MP.png", "HP": "HP.png",
        "LK": "LK.png", "MK": "MK.png", "HK": "HK.png",
    }

    for key, filename in direction_files.items():
        path = os.path.join("images", "direction", filename)
        if os.path.exists(path):
            img = pygame.image.load(path).convert_alpha()
            images[f"dir_{key}"] = pygame.transform.scale(img, (icon_size, icon_size))
        else:
            surf = pygame.Surface((icon_size, icon_size))
            surf.fill((255, 0, 255))
            images[f"dir_{key}"] = surf

    for key, filename in direction_red_files.items():
        path = os.path.join("images", "direction", filename)
        if os.path.exists(path):
            img = pygame.image.load(path).convert_alpha()
            images[f"dir_{key}_red"] = pygame.transform.scale(img, (icon_size, icon_size))
        else:
            images[f"dir_{key}_red"] = images[f"dir_{key}"]

    for key, filename in button_files.items():
        path = os.path.join("images", "button", filename)
        if os.path.exists(path):
            img = pygame.image.load(path).convert_alpha()
            images[f"btn_{key}"] = pygame.transform.scale(img, (icon_size, icon_size))
        else:
            surf = pygame.Surface((icon_size, icon_size))
            surf.fill((255, 0, 255))
            images[f"btn_{key}"] = surf

    return images


# ========== 入力読み取りスレッド ==========

def input_reader_thread(gamepad, event_queue, stop_event):
    while not stop_event.is_set():
        try:
            events = gamepad.read()
            for event in events:
                if stop_event.is_set():
                    return
                event_queue.put(event)
        except Exception:
            if stop_event.is_set():
                return
            time.sleep(0.01)


# ========== 描画関数 ==========

def draw_tabs(screen, active_tab, font, window_width):
    """タブボタンを描画。戻り値は各タブのRectリスト"""
    tab_height = 32
    tab_width = window_width // 2

    tabs = ["入力履歴", "設定"]
    rects = []

    for i, label in enumerate(tabs):
        x = i * tab_width
        rect = pygame.Rect(x, 0, tab_width, tab_height)
        rects.append(rect)

        if i == active_tab:
            pygame.draw.rect(screen, (60, 60, 60), rect)
        else:
            pygame.draw.rect(screen, (40, 40, 40), rect)

        # タブの境界線
        pygame.draw.rect(screen, (100, 100, 100), rect, 1)

        text_surf = font.render(label, True, (220, 220, 220))
        text_rect = text_surf.get_rect(center=rect.center)
        screen.blit(text_surf, text_rect)

    return rects


def draw_history_tab(screen, history, images, settings, y_offset):
    """入力履歴タブの描画"""
    icon_size = settings["icon_size"]
    sep_color = tuple(settings["line_separator_color"])
    max_history = settings["max_history"]
    window_width = settings["window_width"]
    window_height = settings["window_height"]

    display_entries = list(reversed(history[-max_history:]))
    row_height = icon_size + 2
    start_y = y_offset + 4

    for i, entry in enumerate(display_entries):
        y = start_y + i * row_height
        if y + icon_size > window_height:
            break

        direction = entry["direction"]
        buttons = entry["buttons"]
        unstable = entry.get("unstable", False)

        x = 0
        if unstable and direction != "N":
            img_key = f"dir_{direction}_red"
        else:
            img_key = f"dir_{direction}"

        if img_key in images:
            screen.blit(images[img_key], (x, y))

        x = icon_size
        for btn in buttons:
            btn_key = f"btn_{btn}"
            if btn_key in images:
                screen.blit(images[btn_key], (x, y))
                x += icon_size

        line_y = y + icon_size + 1
        pygame.draw.line(screen, sep_color, (0, line_y), (window_width, line_y), 1)


def draw_settings_tab(screen, config, font, font_small, settings, y_offset,
                       waiting_key, waiting_category):
    """設定タブの描画。戻り値はクリック領域のリスト [(rect, key, category), ...]"""
    window_width = settings["window_width"]
    click_areas = []

    row_height = 24
    section_height = 20
    padding_left = 8
    y = y_offset + 4

    # 説明文
    help_text = "Escキーで設定解除"
    help_surf = font_small.render(help_text, True, (180, 180, 100))
    screen.blit(help_surf, (padding_left, y))
    y += 18

    for section_name, items in CONFIG_SECTIONS:
        # セクションヘッダー
        pygame.draw.line(screen, (120, 120, 120), (4, y + section_height - 4),
                         (window_width - 4, y + section_height - 4), 1)
        section_surf = font.render(f"【{section_name}】", True, (200, 200, 200))
        screen.blit(section_surf, (padding_left, y))
        y += section_height + 4

        for key, display_name, category in items:
            row_rect = pygame.Rect(0, y, window_width, row_height)
            click_areas.append((row_rect, key, category))

            # 待機中の項目はハイライト
            is_waiting = (waiting_key == key and waiting_category == category)
            if is_waiting:
                pygame.draw.rect(screen, (80, 80, 40), row_rect)

            # 項目名
            name_surf = font_small.render(display_name, True, (200, 200, 200))
            screen.blit(name_surf, (padding_left, y + 4))

            # 設定値
            input_data = get_input_for_key(config, key, category)
            if is_waiting:
                value_text = "入力待機中..."
                value_color = (255, 255, 100)
            elif input_data:
                value_text = get_input_display_name(input_data)
                value_color = (100, 200, 100)
            else:
                value_text = "未設定"
                value_color = (120, 120, 120)

            value_surf = font_small.render(value_text, True, value_color)
            # 右寄せ
            value_x = window_width - value_surf.get_width() - padding_left
            screen.blit(value_surf, (value_x, y + 4))

            y += row_height

        y += 2  # セクション間余白

    # 保存ボタン
    save_rect = pygame.Rect(padding_left, y + 4, window_width - padding_left * 2, 30)
    pygame.draw.rect(screen, (50, 120, 50), save_rect)
    pygame.draw.rect(screen, (80, 180, 80), save_rect, 2)
    save_text = font.render("保存", True, (220, 220, 220))
    save_text_rect = save_text.get_rect(center=save_rect.center)
    screen.blit(save_text, save_text_rect)

    click_areas.append((save_rect, "__save__", None))

    return click_areas


# ========== 設定タブの入力処理 ==========

def process_config_input(event, axis_seen):
    """
    inputsライブラリのイベントを設定登録用に処理する。
    登録すべき入力があれば辞書を返す。なければNone。
    """
    if event.ev_type == "Sync":
        return None

    if event.ev_type == "Key" and event.state == 1:
        return {"type": "button", "code": event.code}

    elif event.ev_type == "Absolute":
        code = event.code
        value = event.state

        if code in ("ABS_HAT0X", "ABS_HAT0Y"):
            if value != 0:
                return {"type": "hat", "code": code, "value": value}
        else:
            if code not in axis_seen:
                axis_seen[code] = value
            else:
                if abs(value) > 128:
                    direction = "positive" if value > 0 else "negative"
                    return {"type": "axis", "code": code, "direction": direction}

    return None


# ========== メイン ==========

def main():
    # コントローラー確認
    if not inputs_lib.devices.gamepads:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0,
                "コントローラーが検出されませんでした。\n\n"
                "【確認事項】\n"
                "・コントローラーがPCに接続されているか確認してください\n"
                "・Xbox系以外のコントローラー（PlayStation系など）を\n"
                "　お使いの場合は、DS4Windows と ViGEmBus の\n"
                "　インストールが必要です\n\n"
                "DS4Windows: https://ds4-windows.com/\n"
                "ViGEmBus: https://github.com/nefarius/ViGEmBus/releases",
                "格ゲー_入力履歴 - エラー",
                0x10  # MB_ICONERROR
            )
        except Exception:
            print("コントローラーが見つかりません。接続してから再実行してください。")
        return

    gamepad = inputs_lib.devices.gamepads[0]
    print(f"検出: {gamepad.name}")

    # 設定読み込み
    settings = load_settings()
    config = load_config()

    # pygame初期化
    pygame.init()
    screen = pygame.display.set_mode(
        (settings["window_width"], settings["window_height"])
    )
    pygame.display.set_caption("入力履歴")

    # フォント
    font = pygame.font.SysFont("msgothic", 16)
    font_small = pygame.font.SysFont("msgothic", 13)

    # 画像ロード
    images = load_images(settings["icon_size"])

    # 入力ハンドラー
    handler = InputHandler(config, settings)

    # 履歴
    history = []

    # 入力読み取りスレッド
    event_queue = queue.Queue()
    stop_event = threading.Event()
    reader_thread = threading.Thread(
        target=input_reader_thread,
        args=(gamepad, event_queue, stop_event),
        daemon=True,
    )
    reader_thread.start()

    # UI状態
    # config.jsonが空（未設定）なら設定タブで開始
    def check_config_complete(cfg):
        """方向4つと攻撃6つが全部揃っているか"""
        dirs_ok = all(d in cfg.get("directions", {}) for d in ["up", "down", "left", "right"])
        attacks_ok = all(a in cfg.get("buttons", {}) for a in ["LP", "MP", "HP", "LK", "MK", "HK"])
        return dirs_ok and attacks_ok

    config_is_complete = check_config_complete(config)
    active_tab = 0 if config_is_complete else 1
    tab_height = 32
    waiting_key = None       # 入力待機中の設定項目キー
    waiting_category = None  # 入力待機中の設定項目カテゴリ
    axis_seen_config = {}    # 設定用AXIS初期値トラッキング
    settings_click_areas = []
    needs_redraw = True
    save_message = None
    save_message_time = 0

    clock = pygame.time.Clock()
    running = True

    while running:
        # --- pygameイベント処理 ---
        for pg_event in pygame.event.get():
            if pg_event.type == pygame.QUIT:
                running = False

            elif pg_event.type == pygame.MOUSEBUTTONDOWN and pg_event.button == 1:
                mx, my = pg_event.pos

                # タブクリック判定
                tab_width = settings["window_width"] // 2
                if my < tab_height:
                    new_tab = mx // tab_width
                    if new_tab != active_tab:
                        active_tab = new_tab
                        waiting_key = None
                        waiting_category = None
                        needs_redraw = True

                # 設定タブのクリック判定
                elif active_tab == 1:
                    for rect, key, category in settings_click_areas:
                        if rect.collidepoint(mx, my):
                            if key == "__save__":
                                save_config(config)
                                config_is_complete = check_config_complete(config)
                                if config_is_complete:
                                    handler = InputHandler(config, settings)
                                    history.clear()
                                    save_message = "保存しました"
                                else:
                                    save_message = "保存しました\n（方向・攻撃ボタン未設定のため履歴機能は無効）"
                                save_message_time = time.perf_counter()
                                needs_redraw = True
                            else:
                                # 入力待機開始
                                waiting_key = key
                                waiting_category = category
                                axis_seen_config = {}
                                needs_redraw = True
                            break

            elif pg_event.type == pygame.KEYDOWN:
                # 設定タブでEscキー → 設定解除
                if active_tab == 1 and pg_event.key == pygame.K_ESCAPE:
                    if waiting_key is not None:
                        clear_input_for_key(config, waiting_key, waiting_category)
                        waiting_key = None
                        waiting_category = None
                        needs_redraw = True

        # --- コントローラーイベント処理 ---
        while not event_queue.empty():
            try:
                event = event_queue.get_nowait()
            except queue.Empty:
                break

            if active_tab == 0 and config_is_complete:
                # 履歴タブ → 通常の入力処理
                handler.process_event(event)

            elif active_tab == 1 and waiting_key is not None:
                # 設定タブで入力待機中 → 設定登録
                result = process_config_input(event, axis_seen_config)
                if result is not None:
                    set_input_for_key(config, waiting_key, waiting_category, result)
                    waiting_key = None
                    waiting_category = None
                    needs_redraw = True

        # --- デバウンスチェック（履歴タブかつ設定完了時のみ） ---
        if active_tab == 0 and config_is_complete:
            entry = handler.check_debounce()
            if entry is not None:
                history.append(entry)
                handler.mark_unstable(history)
                needs_redraw = True

        # --- 描画 ---
        if needs_redraw or active_tab == 0 or (save_message and time.perf_counter() - save_message_time < 2.0):
            bg_color = tuple(settings["background_color"])
            screen.fill(bg_color)

            # タブ描画
            draw_tabs(screen, active_tab, font, settings["window_width"])

            if active_tab == 0:
                draw_history_tab(screen, history, images, settings, tab_height)
            elif active_tab == 1:
                settings_click_areas = draw_settings_tab(
                    screen, config, font, font_small, settings, tab_height,
                    waiting_key, waiting_category,
                )

            # 保存メッセージ表示（2秒間）
            if save_message and time.perf_counter() - save_message_time < 2.0:
                lines = save_message.split("\n")
                for i, line in enumerate(lines):
                    msg_surf = font_small.render(line, True, (100, 255, 100))
                    msg_rect = msg_surf.get_rect(
                        centerx=settings["window_width"] // 2,
                        bottom=settings["window_height"] - 4 - (len(lines) - 1 - i) * 16,
                    )
                    screen.blit(msg_surf, msg_rect)
            else:
                save_message = None

            pygame.display.flip()
            needs_redraw = False

        clock.tick(240)

    stop_event.set()
    pygame.quit()


if __name__ == "__main__":
    main()
