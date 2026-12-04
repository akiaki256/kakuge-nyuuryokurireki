import json
import os

CONFIG_FILE = "config.json"

# マッピング対象の定義
DIRECTION_KEYS = ["up", "down", "left", "right"]
DIRECTION_NAMES = {"up": "上", "down": "下", "left": "左", "right": "右"}

ATTACK_BUTTONS = ["LP", "MP", "HP", "LK", "MK", "HK"]
ATTACK_NAMES = {
    "LP": "弱パンチ", "MP": "中パンチ", "HP": "強パンチ",
    "LK": "弱キック", "MK": "中キック", "HK": "強キック",
}

MACRO_BUTTONS = {
    "LP+LK": {"name": "弱P＋弱K", "decompose": ["LP", "LK"]},
    "MP+MK": {"name": "中P＋中K", "decompose": ["MP", "MK"]},
    "HP+HK": {"name": "強P＋強K", "decompose": ["HP", "HK"]},
    "LP+MP": {"name": "弱P＋中P", "decompose": ["LP", "MP"]},
    "LP+HP": {"name": "弱P＋強P", "decompose": ["LP", "HP"]},
    "MP+HP": {"name": "中P＋強P", "decompose": ["MP", "HP"]},
    "LP+MP+HP": {"name": "弱P＋中P＋強P", "decompose": ["LP", "MP", "HP"]},
    "LK+MK": {"name": "弱K＋中K", "decompose": ["LK", "MK"]},
    "LK+HK": {"name": "弱K＋強K", "decompose": ["LK", "HK"]},
    "MK+HK": {"name": "中K＋強K", "decompose": ["MK", "HK"]},
    "LK+MK+HK": {"name": "弱K＋中K＋強K", "decompose": ["LK", "MK", "HK"]},
}

# 設定項目を順番に並べたリスト（UIで使う）
# (セクション名, [(キー, 表示名, カテゴリ), ...])
CONFIG_SECTIONS = [
    ("方向キー", [
        ("up", "上", "direction"),
        ("down", "下", "direction"),
        ("left", "左", "direction"),
        ("right", "右", "direction"),
    ]),
    ("攻撃ボタン", [
        ("LP", "弱パンチ", "button"),
        ("MP", "中パンチ", "button"),
        ("HP", "強パンチ", "button"),
        ("LK", "弱キック", "button"),
        ("MK", "中キック", "button"),
        ("HK", "強キック", "button"),
    ]),
    ("同時押しボタン", [
        ("LP+LK", "弱P＋弱K", "macro"),
        ("MP+MK", "中P＋中K", "macro"),
        ("HP+HK", "強P＋強K", "macro"),
        ("LP+MP", "弱P＋中P", "macro"),
        ("LP+HP", "弱P＋強P", "macro"),
        ("MP+HP", "中P＋強P", "macro"),
        ("LP+MP+HP", "弱P＋中P＋強P", "macro"),
        ("LK+MK", "弱K＋中K", "macro"),
        ("LK+HK", "弱K＋強K", "macro"),
        ("MK+HK", "中K＋強K", "macro"),
        ("LK+MK+HK", "弱K＋中K＋強K", "macro"),
    ]),
]


def save_config(config):
    """コンフィグをJSONファイルに保存"""
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


def load_config():
    """コンフィグをJSONファイルから読み込み。なければ空の設定を返す"""
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"directions": {}, "buttons": {}}


def get_input_display_name(input_data):
    """入力データから表示用の名前を返す"""
    if input_data is None:
        return ""
    if input_data["type"] == "button":
        return input_data["code"]
    elif input_data["type"] == "hat":
        return f"{input_data['code']} ({input_data['value']:+d})"
    elif input_data["type"] == "axis":
        return f"{input_data['code']} ({input_data['direction']})"
    return ""


def get_input_for_key(config, key, category):
    """設定からキーに対応する入力データを取得"""
    if category == "direction":
        return config.get("directions", {}).get(key)
    else:  # button or macro
        btn_data = config.get("buttons", {}).get(key)
        if btn_data:
            return btn_data.get("input")
    return None


def set_input_for_key(config, key, category, input_data):
    """設定にキーの入力データを登録"""
    if category == "direction":
        if "directions" not in config:
            config["directions"] = {}
        config["directions"][key] = input_data
    else:  # button or macro
        if "buttons" not in config:
            config["buttons"] = {}
        if category == "macro" and key in MACRO_BUTTONS:
            config["buttons"][key] = {
                "input": input_data,
                "decompose": MACRO_BUTTONS[key]["decompose"],
            }
        else:
            config["buttons"][key] = {"input": input_data}


def clear_input_for_key(config, key, category):
    """設定からキーの入力データを削除"""
    if category == "direction":
        config.get("directions", {}).pop(key, None)
    else:
        config.get("buttons", {}).pop(key, None)
