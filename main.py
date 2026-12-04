import ctypes
import json
import os
import sys
import threading
import queue
import time

import pygame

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

# 履歴タブの背景モード（設定タブの「背景」をクリックするたびに次へ切り替わる）
BACKGROUND_MODES = ["normal", "transparent", "green"]
BACKGROUND_MODE_NAMES = {
    "normal": "通常",
    "transparent": "透過",
    "green": "グリーンバック",
}
# 透過モードで透明にする色。アイコンのふちが目立たないよう黒に近く、
# かつアイコンに使われていない色にする
TRANSPARENT_COLOR = (1, 0, 2)
GREEN_COLOR = (0, 255, 0)

MIN_WINDOW_HEIGHT = 120

# メニューバーの項目（並び順がタブ番号）
MENU_LABELS = ["入力履歴", "設定"]
MENU_ID_BASE = 1000

# タイトルバーとメニューバーの色
BAR_COLOR = (40, 40, 40)
BAR_SELECTED_COLOR = (60, 60, 60)
BAR_HOVER_COLOR = (75, 75, 75)
BAR_TEXT_COLOR = (220, 220, 220)
MENU_ITEM_SIZES = [(64, 20), (40, 20)]  # MENU_LABELSと同じ並び


# ========== 設定読み込み ==========

def load_settings():
    defaults = {
        "debounce_ms": 13,
        "unstable_ms": 29,
        "window_width": 280,
        "window_height": 720,
        "icon_size": 40,
        "background_color": [80, 80, 80],
        "line_separator_color": [100, 100, 100],
        "background_mode": "normal",
    }
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
            defaults.update(loaded)
    if defaults["background_mode"] not in BACKGROUND_MODES:
        defaults["background_mode"] = "normal"
    return defaults


def save_settings(settings):
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)


# ========== 背景モード ==========

def get_background_color(settings, active_tab):
    """背景色を返す。設定タブは文字が読めるように常に通常の背景"""
    if active_tab == 0:
        if settings["background_mode"] == "transparent":
            return TRANSPARENT_COLOR
        if settings["background_mode"] == "green":
            return GREEN_COLOR
    return tuple(settings["background_color"])


def apply_window_transparency(enabled):
    """ウィンドウのTRANSPARENT_COLORの部分を透明にする／元に戻す"""
    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x80000
    LWA_COLORKEY = 0x1

    user32 = ctypes.WinDLL("user32")
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    user32.SetLayeredWindowAttributes.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_ubyte, ctypes.c_uint32,
    ]

    hwnd = pygame.display.get_wm_info()["window"]
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if enabled:
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
        r, g, b = TRANSPARENT_COLOR
        user32.SetLayeredWindowAttributes(hwnd, r | (g << 8) | (b << 16), 0, LWA_COLORKEY)
    else:
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style & ~WS_EX_LAYERED)


# ========== ウィンドウ（メニューバー・サイズ変更） ==========

class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MINMAXINFO(ctypes.Structure):
    _fields_ = [("reserved", POINT), ("max_size", POINT), ("max_position", POINT),
                ("min_track", POINT), ("max_track", POINT)]


class MEASUREITEMSTRUCT(ctypes.Structure):
    _fields_ = [("ctl_type", ctypes.c_uint), ("ctl_id", ctypes.c_uint),
                ("item_id", ctypes.c_uint), ("item_width", ctypes.c_uint),
                ("item_height", ctypes.c_uint), ("item_data", ctypes.c_size_t)]


class DRAWITEMSTRUCT(ctypes.Structure):
    _fields_ = [("ctl_type", ctypes.c_uint), ("ctl_id", ctypes.c_uint),
                ("item_id", ctypes.c_uint), ("item_action", ctypes.c_uint),
                ("item_state", ctypes.c_uint), ("hwnd_item", ctypes.c_void_p),
                ("hdc", ctypes.c_void_p), ("rect", RECT),
                ("item_data", ctypes.c_size_t)]


class MENUINFO(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("mask", ctypes.c_uint),
                ("style", ctypes.c_uint), ("max_height", ctypes.c_uint),
                ("background", ctypes.c_void_p), ("help_id", ctypes.c_uint),
                ("menu_data", ctypes.c_size_t)]


class MENUBARINFO(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("bar", RECT), ("menu", ctypes.c_void_p),
                ("hwnd_menu", ctypes.c_void_p), ("focused", ctypes.c_uint)]


def to_colorref(color):
    r, g, b = color
    return r | (g << 8) | (b << 16)


class NativeWindow:
    """暗い色のメニューバーを付け、横幅を固定する（縦だけサイズ変更できる）"""

    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
        ctypes.c_size_t, ctypes.c_ssize_t,
    )

    def __init__(self, width, height):
        self.hwnd = pygame.display.get_wm_info()["window"]
        self.frame_width = None
        self.frame_height = None
        self.selected_tab = None
        self.active_tab = 0

        u = self.user32 = ctypes.WinDLL("user32")
        u.CreateMenu.restype = ctypes.c_void_p
        u.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
        u.SetMenu.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        u.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
        u.IsZoomed.argtypes = [ctypes.c_void_p]
        u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        u.SetWindowLongPtrW.restype = ctypes.c_void_p
        u.CallWindowProcW.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t,
        ]
        u.CallWindowProcW.restype = ctypes.c_ssize_t

        self._set_icon()
        self._set_dark_title_bar()
        self._prepare_drawing()

        # メニューの描画メッセージを受け取れるよう、メニューより先に差し替える
        # コールバックは破棄されないように保持しておく
        GWLP_WNDPROC = -4
        self._callback = self.WNDPROC(self._window_proc)
        self._original = u.SetWindowLongPtrW(
            self.hwnd, GWLP_WNDPROC, ctypes.cast(self._callback, ctypes.c_void_p))

        MF_OWNERDRAW = 0x0100
        menu = u.CreateMenu()
        for i in range(len(MENU_LABELS)):
            u.AppendMenuW(menu, MF_OWNERDRAW, MENU_ID_BASE + i, None)
        MIM_BACKGROUND = 0x2
        info = MENUINFO(size=ctypes.sizeof(MENUINFO), mask=MIM_BACKGROUND,
                        background=self._brushes[BAR_COLOR])
        u.SetMenuInfo(menu, ctypes.byref(info))
        u.SetMenu(self.hwnd, menu)

        # メニューバーの分だけ縮んだ描画領域を、指定サイズに戻す
        outer, inner = RECT(), RECT()
        u.GetWindowRect(self.hwnd, outer)
        u.GetClientRect(self.hwnd, inner)
        self.frame_width = (outer.right - outer.left) - inner.right + width
        extra_height = (outer.bottom - outer.top) - inner.bottom
        self.frame_height = extra_height + MIN_WINDOW_HEIGHT
        SWP_NOMOVE_NOZORDER = 0x0002 | 0x0004
        u.SetWindowPos(self.hwnd, None, 0, 0, self.frame_width,
                       extra_height + height, SWP_NOMOVE_NOZORDER)

    def _window_proc(self, hwnd, msg, wparam, lparam):
        WM_GETMINMAXINFO = 0x0024
        WM_DRAWITEM = 0x002B
        WM_MEASUREITEM = 0x002C
        WM_NCPAINT = 0x0085
        WM_NCACTIVATE = 0x0086
        WM_COMMAND = 0x0111
        if msg == WM_MEASUREITEM and wparam == 0:
            item = ctypes.cast(lparam, ctypes.POINTER(MEASUREITEMSTRUCT)).contents
            item.item_width, item.item_height = MENU_ITEM_SIZES[item.item_id - MENU_ID_BASE]
            return 1
        if msg == WM_DRAWITEM and wparam == 0:
            self._draw_menu_item(ctypes.cast(lparam, ctypes.POINTER(DRAWITEMSTRUCT)).contents)
            return 1
        if msg == WM_COMMAND:
            tab = (wparam & 0xFFFF) - MENU_ID_BASE
            if 0 <= tab < len(MENU_LABELS):
                self.selected_tab = tab
                return 0
        result = self.user32.CallWindowProcW(self._original, hwnd, msg, wparam, lparam)
        if msg in (WM_NCPAINT, WM_NCACTIVATE):
            self._hide_menu_border()
        if msg == WM_GETMINMAXINFO and self.frame_height is not None:
            info = ctypes.cast(lparam, ctypes.POINTER(MINMAXINFO)).contents
            info.min_track.x = info.max_track.x = info.max_size.x = self.frame_width
            info.min_track.y = self.frame_height
        return result

    def _set_icon(self):
        """exeに埋め込んだアイコン（開発中はicon.ico）をウィンドウに設定する"""
        WM_SETICON = 0x0080
        ICON_SMALL, ICON_BIG = 0, 1
        path = sys.executable if getattr(sys, 'frozen', False) else "icon.ico"

        extract = ctypes.WinDLL("shell32").ExtractIconExW
        extract.argtypes = [ctypes.c_wchar_p, ctypes.c_int,
                            ctypes.POINTER(ctypes.c_void_p),
                            ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint]
        send = self.user32.SendMessageW
        send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
        send.restype = ctypes.c_ssize_t

        large, small = ctypes.c_void_p(), ctypes.c_void_p()
        extract(path, 0, ctypes.byref(large), ctypes.byref(small), 1)
        if large.value:
            send(self.hwnd, WM_SETICON, ICON_BIG, large)
        if small.value:
            send(self.hwnd, WM_SETICON, ICON_SMALL, small)

    def _set_dark_title_bar(self):
        """タイトルバーを暗くする（未対応のWindowsでは何も起きない）"""
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        DWMWA_CAPTION_COLOR = 35  # Windows 11のみ
        DWMWA_TEXT_COLOR = 36     # Windows 11のみ
        set_attribute = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
        set_attribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        for attribute, value in (
            (DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
            (DWMWA_CAPTION_COLOR, to_colorref(BAR_COLOR)),
            (DWMWA_TEXT_COLOR, to_colorref(BAR_TEXT_COLOR)),
        ):
            data = ctypes.c_uint(value)
            set_attribute(self.hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))

    def _prepare_drawing(self):
        """メニューバーの描画に使う関数・ブラシ・フォントを用意する"""
        ptr, uint, text = ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p
        u = self.user32
        u.FillRect.argtypes = [ptr, ctypes.POINTER(RECT), ptr]
        u.DrawTextW.argtypes = [ptr, text, ctypes.c_int, ctypes.POINTER(RECT), uint]
        u.SetMenuInfo.argtypes = [ptr, ptr]
        u.DrawMenuBar.argtypes = [ptr]
        u.GetMenuBarInfo.argtypes = [ptr, ctypes.c_long, ctypes.c_long, ptr]
        u.GetWindowDC.argtypes = [ptr]
        u.GetWindowDC.restype = ptr
        u.ReleaseDC.argtypes = [ptr, ptr]

        g = self.gdi32 = ctypes.WinDLL("gdi32")
        g.CreateSolidBrush.argtypes = [uint]
        g.CreateSolidBrush.restype = ptr
        g.CreateFontW.argtypes = [ctypes.c_int] * 5 + [uint] * 8 + [text]
        g.CreateFontW.restype = ptr
        g.SelectObject.argtypes = [ptr, ptr]
        g.SelectObject.restype = ptr
        g.SetTextColor.argtypes = [ptr, uint]
        g.SetBkMode.argtypes = [ptr, ctypes.c_int]

        self._brushes = {
            color: g.CreateSolidBrush(to_colorref(color))
            for color in (BAR_COLOR, BAR_SELECTED_COLOR, BAR_HOVER_COLOR)
        }
        DEFAULT_CHARSET, CLEARTYPE_QUALITY = 1, 5
        self._font = g.CreateFontW(-12, 0, 0, 0, 400, 0, 0, 0, DEFAULT_CHARSET,
                                   0, 0, CLEARTYPE_QUALITY, 0, "Yu Gothic UI")

    def _draw_menu_item(self, item):
        """メニューバーの項目を描く。表示中のタブは少し明るくする"""
        ODS_SELECTED, ODS_HOTLIGHT = 0x0001, 0x0040
        DT_CENTER_VCENTER_SINGLELINE = 0x1 | 0x4 | 0x20
        TRANSPARENT = 1
        tab = item.item_id - MENU_ID_BASE
        if item.item_state & (ODS_SELECTED | ODS_HOTLIGHT):
            color = BAR_HOVER_COLOR
        elif tab == self.active_tab:
            color = BAR_SELECTED_COLOR
        else:
            color = BAR_COLOR
        self.user32.FillRect(item.hdc, item.rect, self._brushes[color])
        old_font = self.gdi32.SelectObject(item.hdc, self._font)
        self.gdi32.SetTextColor(item.hdc, to_colorref(BAR_TEXT_COLOR))
        self.gdi32.SetBkMode(item.hdc, TRANSPARENT)
        self.user32.DrawTextW(item.hdc, MENU_LABELS[tab], -1, item.rect,
                              DT_CENTER_VCENTER_SINGLELINE)
        self.gdi32.SelectObject(item.hdc, old_font)

    def _hide_menu_border(self):
        """Windowsがメニューバーの下に引く明るい線を塗りつぶす"""
        OBJID_MENU = -3
        info = MENUBARINFO(size=ctypes.sizeof(MENUBARINFO))
        window = RECT()
        if not self.user32.GetMenuBarInfo(self.hwnd, OBJID_MENU, 0, ctypes.byref(info)):
            return
        self.user32.GetWindowRect(self.hwnd, window)
        top = info.bar.bottom - window.top
        line = RECT(info.bar.left - window.left, top, info.bar.right - window.left, top + 1)
        hdc = self.user32.GetWindowDC(self.hwnd)
        self.user32.FillRect(hdc, line, self._brushes[BAR_COLOR])
        self.user32.ReleaseDC(self.hwnd, hdc)

    def set_active_tab(self, tab):
        """メニューバーで強調するタブを変える"""
        self.active_tab = tab
        self.user32.DrawMenuBar(self.hwnd)
        self._hide_menu_border()

    def take_selected_tab(self):
        """メニューで選ばれたタブ番号を返す。なければNone"""
        tab, self.selected_tab = self.selected_tab, None
        return tab

    def is_maximized(self):
        return bool(self.user32.IsZoomed(self.hwnd))

    def close(self):
        """ウィンドウプロシージャを元に戻す"""
        self.user32.SetWindowLongPtrW(self.hwnd, -4, self._original)


# ========== 画像ロード ==========

def add_outline(image, width=2):
    """画像に黒いふちを付けて返す（明るい背景でも見えるように）"""
    shape = pygame.mask.from_surface(image, 127).to_surface(
        setcolor=(0, 0, 0, 255), unsetcolor=(0, 0, 0, 0))
    result = pygame.Surface(image.get_size(), pygame.SRCALPHA)
    for dx in range(-width, width + 1):
        for dy in range(-width, width + 1):
            if dx * dx + dy * dy <= width * width + 1:
                result.blit(shape, (dx, dy))
    result.blit(image, (0, 0))
    return result


def make_outlined_images(images):
    """矢印だけにふちを付けた画像一式を返す（Nとボタンは元からふちがある）"""
    return {
        key: add_outline(img) if key.startswith("dir_") and key != "dir_N" else img
        for key, img in images.items()
    }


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

def draw_history_tab(screen, history, images, settings, y_offset):
    """入力履歴タブの描画"""
    icon_size = settings["icon_size"]
    sep_color = tuple(settings["line_separator_color"])
    window_width = settings["window_width"]
    window_height = settings["window_height"]

    row_height = icon_size + 2
    start_y = y_offset + 4
    # ウィンドウの高さに入る行数だけ表示する
    max_rows = max(1, (window_height - start_y + 2) // row_height)
    display_entries = list(reversed(history[-max_rows:]))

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
        if settings["background_mode"] == "normal":
            pygame.draw.line(screen, sep_color, (0, line_y), (window_width, line_y), 1)


def draw_settings_tab(screen, config, font, font_small, settings, y_offset,
                       waiting_key, waiting_category):
    """設定タブの描画。戻り値は (クリック領域のリスト [(rect, key, category), ...], 中身の高さ)"""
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

    # 背景モード（クリックで切り替え）
    bg_rect = pygame.Rect(0, y, window_width, 20)
    click_areas.append((bg_rect, "__background__", None))
    name_surf = font_small.render("背景（クリックで切替）", True, (200, 200, 200))
    screen.blit(name_surf, (padding_left, y + 3))
    value_text = BACKGROUND_MODE_NAMES[settings["background_mode"]]
    value_surf = font_small.render(value_text, True, (100, 200, 255))
    screen.blit(value_surf, (window_width - value_surf.get_width() - padding_left, y + 3))
    y += 20

    # 保存ボタン
    save_rect = pygame.Rect(padding_left, y, window_width - padding_left * 2, 30)
    pygame.draw.rect(screen, (50, 120, 50), save_rect)
    pygame.draw.rect(screen, (80, 180, 80), save_rect, 2)
    save_text = font.render("保存", True, (220, 220, 220))
    save_text_rect = save_text.get_rect(center=save_rect.center)
    screen.blit(save_text, save_text_rect)

    click_areas.append((save_rect, "__save__", None))

    content_height = save_rect.bottom + 10 - y_offset
    return click_areas, content_height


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
        (settings["window_width"], settings["window_height"]), pygame.RESIZABLE
    )
    pygame.display.set_caption("入力履歴")
    native_window = NativeWindow(settings["window_width"], settings["window_height"])
    if settings["background_mode"] == "transparent":
        apply_window_transparency(True)

    # フォント
    font = pygame.font.SysFont("msgothic", 16)
    font_small = pygame.font.SysFont("msgothic", 13)

    # 画像ロード
    images = load_images(settings["icon_size"])
    outlined_images = make_outlined_images(images)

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
    native_window.set_active_tab(active_tab)
    settings_scroll = 0
    settings_content_height = 0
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

            elif pg_event.type == pygame.VIDEORESIZE:
                screen = pygame.display.get_surface()
                settings["window_height"] = screen.get_height()
                needs_redraw = True

            elif pg_event.type == pygame.MOUSEWHEEL and active_tab == 1:
                settings_scroll -= pg_event.y * 40
                needs_redraw = True

            elif pg_event.type == pygame.MOUSEBUTTONDOWN and pg_event.button == 1:
                mx, my = pg_event.pos

                # 設定タブのクリック判定
                if active_tab == 1:
                    for rect, key, category in settings_click_areas:
                        if rect.collidepoint(mx, my):
                            if key == "__save__":
                                save_config(config)
                                save_settings(settings)
                                config_is_complete = check_config_complete(config)
                                if config_is_complete:
                                    handler = InputHandler(config, settings)
                                    history.clear()
                                    save_message = "保存しました"
                                else:
                                    save_message = "保存しました\n（方向・攻撃ボタン未設定のため履歴機能は無効）"
                                save_message_time = time.perf_counter()
                                needs_redraw = True
                            elif key == "__background__":
                                index = BACKGROUND_MODES.index(settings["background_mode"])
                                mode = BACKGROUND_MODES[(index + 1) % len(BACKGROUND_MODES)]
                                settings["background_mode"] = mode
                                apply_window_transparency(mode == "transparent")
                                waiting_key = None
                                waiting_category = None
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

        # --- メニューバーでのタブ切り替え ---
        new_tab = native_window.take_selected_tab()
        if new_tab is not None and new_tab != active_tab:
            active_tab = new_tab
            native_window.set_active_tab(active_tab)
            waiting_key = None
            waiting_category = None
            settings_scroll = 0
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
            screen.fill(get_background_color(settings, active_tab))

            if active_tab == 0:
                is_normal = settings["background_mode"] == "normal"
                draw_history_tab(
                    screen, history, images if is_normal else outlined_images, settings, 0,
                )
            elif active_tab == 1:
                max_scroll = max(0, settings_content_height - settings["window_height"])
                settings_scroll = max(0, min(settings_scroll, max_scroll))
                settings_click_areas, settings_content_height = draw_settings_tab(
                    screen, config, font, font_small, settings, -settings_scroll,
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

    # 次回も同じ高さで開く（保存していないほかの設定は書き込まない）
    if not native_window.is_maximized():
        saved = load_settings()
        if saved["window_height"] != settings["window_height"]:
            saved["window_height"] = settings["window_height"]
            save_settings(saved)

    stop_event.set()
    native_window.close()
    pygame.quit()


if __name__ == "__main__":
    main()
